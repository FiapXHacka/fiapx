# ADR-0014: Escalabilidade — HPA nas APIs, KEDA no worker

- **Status:** Proposto
- **Data:** 2026-11-23
- **Decisores:** time FIAP X
- **Requisitos relacionados:** RF-01, RF-02, RNF-02

## Contexto

CPU é um sinal ruim para escalar o worker: quando a CPU sobe, a fila já cresceu. O sinal certo é a **profundidade da fila**.
As APIs, por outro lado, têm carga proporcional a requisições, e para elas CPU funciona bem.

## Decisão

| Componente | Mecanismo | Configuração inicial |
|---|---|---|
| `video-processor` | **KEDA `ScaledObject`** com o scaler `rabbitmq` (modo `QueueLength`) | `queueLength: 2`, `minReplicaCount: 1` (0 fora da demo), `maxReplicaCount: 10`, `cooldownPeriod: 120` |
| `video-api`, `identity-service` | **HPA** por CPU | 2–6 réplicas, alvo de 70% de CPU |
| `notification-service` | Réplica fixa (2) | Volume baixo |
| Nós | Cluster Autoscaler (IRSA, descoberta dos node groups por tag) | `general` e `processing`: 1–4 nós cada |

Concorrência **dentro** do worker: `WORKER_CONCURRENCY` (padrão 2) goroutines por pod, cada uma com seu canal e prefetch 1.
O ffmpeg roda com `-threads` limitado para que `concurrency × threads ≈ vCPU do pod`.

Recursos do pod do worker: `requests: cpu 1, memory 512Mi, ephemeral-storage 8Gi`; `limits: cpu 2, memory 1Gi, ephemeral-storage 16Gi`
(dois vídeos por pod, cada um com o original de até 500 MB e os frames). O pod tem `nodeSelector` e *toleration* para o
node group `processing` (taint `workload=processing:NoSchedule`).

`PodDisruptionBudget` com `maxUnavailable: 1` (com `minAvailable: 1` e uma réplica só, nenhum nó poderia ser drenado) e
`terminationGracePeriodSeconds: 1620` (27 min) no worker: no SIGTERM, ele para de consumir e
**termina o vídeo atual**. O valor cobre a entrega mais longa possível (`JOB_TIMEOUT` de 25 min, ver o *Orçamento de tempo* do
[ADR-0007](0007-entrega-confiavel-outbox-inbox.md)), porque toda interrupção gasta uma entrega do `x-delivery-limit`. Com um
prazo menor, scale-in e rollouts levariam vídeos longos e saudáveis a `MAX_ATTEMPTS_EXCEEDED`.
Um pod ocioso sai na hora; o prazo só é usado por quem está processando.

Nos nós `processing`, a remoção também precisa respeitar o prazo: anotação `cluster-autoscaler.kubernetes.io/safe-to-evict: "false"`
(ou `karpenter.sh/do-not-disrupt: "true"`) nos pods do worker, já que o Cluster Autoscaler espera só 10 min por padrão.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| HPA por CPU no worker | Reage tarde e não escala de/para zero. |
| HPA com métrica externa (Prometheus Adapter) | Funciona, mas é mais peças que o KEDA para o mesmo resultado. |
| KEDA `ScaledJob` (um Job por mensagem) | Não sofre scale-in no meio, mas paga o início de um pod por vídeo e perde a concorrência por pod. O prazo maior resolve o mesmo problema com menos mudança. |
| Réplicas fixas | Não atende "escalável" e desperdiça recurso fora de pico. |

## Consequências

**Positivas**
- O requisito "vários vídeos ao mesmo tempo" é atendido em duas dimensões: goroutines por pod e pods por fila.
- Demo: enviar 20 vídeos e mostrar os pods subindo (`kubectl get pods -w`) e a fila drenando no Grafana.

**Negativas / riscos**
- Um rollout ou scale-in pode levar até 27 min para concluir quando há vídeos longos em andamento.
- Escalar de zero tem *cold start* (pull de imagem + nó novo). Mitigação: `minReplicaCount: 1` e imagem pequena.
