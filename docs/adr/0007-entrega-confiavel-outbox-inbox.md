# ADR-0007: Entrega confiável — outbox, inbox, publisher confirms e idempotência

- **Status:** Proposto
- **Data:** 2026-11-23
- **Decisores:** time FIAP X
- **Requisitos relacionados:** RF-02 (não perder requisição), RF-04 (status correto)

## Contexto

"Não perder nenhuma requisição" falha nos pontos entre sistemas:
1. A API grava no banco e o broker cai antes do `publish`: o vídeo fica parado em `UPLOADED` para sempre.
2. A API publica e o banco faz rollback: o worker processa um vídeo que não existe.
3. O worker processa e cai antes do `ack`: a mensagem é reentregue e o vídeo é processado duas vezes.
4. O worker cai em loop (OOM, vídeo malicioso): mensagem venenosa.

## Decisão

| Ponto | Mecanismo |
|---|---|
| Serviços .NET publicando | **Transactional outbox:** o evento é gravado em `outbox_messages` na **mesma transação** da mudança de estado. Um `BackgroundService` publica com *publisher confirms* e marca `published_at`. Cada réplica trava seu lote com `SELECT … FOR UPDATE SKIP LOCKED`, então duas réplicas nunca publicam a mesma linha ao mesmo tempo. No shutdown, o que o broker já confirmou é gravado antes de sair. Só uma queda entre o *confirm* e o commit gera duplicata, e a inbox a absorve. |
| Evento sem fila de destino | Publicação com `mandatory=true` em todos os serviços: sem fila vinculada, a publicação falha e o evento **continua na outbox**, em vez de ser descartado. Como a outbox publica em ordem, um evento sem fila segura os seguintes; por isso a topologia inteira é criada pela infraestrutura antes dos serviços ([04-mensageria](../architecture/04-mensageria.md)) e a idade da mensagem pendente mais antiga precisa de alerta. |
| Serviços .NET consumindo | **Inbox:** `inbox_messages(message_id, consumer)` com PK composta, gravada na mesma transação do efeito. Duplicata vira no-op + ack. |
| Worker Go (sem banco) publicando | Publica o evento de resultado com *publisher confirms* e **só depois** dá ack na mensagem de entrada. Uma queda entre os dois passos gera reprocessamento, nunca perda. |
| Worker Go idempotente | O resultado tem chave determinística `results/{userId}/{videoId}/frames.zip`. Se o objeto já existir com metadado `x-amz-meta-frame-count` válido, o worker só republica `video.processed`; sem o metadado, processa de novo. Cada execução usa sua própria pasta em `/work`, então duas entregas simultâneas não se atrapalham. |
| Status monotônico | A `video-api` só aplica transições permitidas pela máquina de estados (ver [05-dados](../architecture/05-dados.md)). Evento fora de ordem ou repetido é ignorado. Há também controle otimista por coluna `version`. |
| Falha no handler | **Retry em processo** com backoff exponencial e jitter (.NET: 3 tentativas a partir de 200 ms; worker: por operação, até ~6 min, ver [ADR-0018](0018-regras-de-processamento-de-video.md)). Esgotou → `basic.reject(requeue=false)` → DLX → `*.dlq`. **Nunca `basic.nack(requeue=true)` para falha:** a reentrega é imediata, sem backoff, e gasta o `x-delivery-limit` em milissegundos. |
| Queda do processo no meio da mensagem | A conexão cai, o broker reentrega e **incrementa** o `delivery-count`; o `x-delivery-limit` (3 no worker, 5 nos .NET) manda para a DLQ (ex.: vídeo que sempre causa OOM). O limite conta **reentregas**: com 3, a mensagem é entregue até 4 vezes. |
| Shutdown / cancelamento | `basic.nack(requeue=true)`: a mensagem volta na hora para outro consumidor. **Gasta uma entrega** do limite (medido no RabbitMQ 4.2.9), então o worker deve terminar o vídeo no shutdown, não devolvê-lo ([ADR-0014](0014-escalabilidade-hpa-keda.md)). |
| Tipo desconhecido / envelope sem `id` | `ack` + log (*tolerant reader*). Tipo **ligado à fila** mas ainda sem handler → `reject(false)` → DLQ, para não perder o evento. Tipo conhecido com `data` inválido → `reject(false)` → DLQ. |
| Serviço sem handler registrado | O consumer não é iniciado; as mensagens esperam na fila durável (nada vai para a DLQ). |
| DLQ do worker | O próprio worker consome `video-processor.video-uploaded.dlq` e publica `video.processing-failed` com `errorCode=MAX_ATTEMPTS_EXCEEDED`. |
| Rede de segurança | Job de reconciliação na `video-api` (a cada 5 min): `PROCESSING` há mais de **45 min** desde o último `video.processing-started`, ou `UPLOADED` há mais de **6 h**, vira `FAILED` (`PROCESSING_TIMEOUT`) e o evento é publicado. Se o `video.processed` chegar depois, o vídeo passa para `COMPLETED`. |

## Orçamento de tempo

Cada limite cabe no seguinte. Mudar um exige rever os de baixo (o worker recusa subir se os três primeiros não couberem):

| Limite | Valor | Onde |
|---|---|---|
| ffprobe + ffmpeg | 15 min | `FFMPEG_TIMEOUT` (worker) |
| Uma entrega completa (download, extração, upload e retries) | 25 min | `JOB_TIMEOUT` (worker) |
| Terminar o vídeo atual no SIGTERM | 26 min | `SHUTDOWN_TIMEOUT` (worker) |
| Kubernetes esperar antes do SIGKILL | 27 min (1620 s) | `terminationGracePeriodSeconds` |
| RabbitMQ esperar o ack | 40 min | `x-consumer-timeout` da fila |
| Reconciliador desistir de um `PROCESSING` | 45 min desde o último `processing-started` | `video-api` |
| Reconciliador desistir de um `UPLOADED` | 6 h | `video-api` |

- `PROCESSING` é contado a partir de `processing_started_at`, e **cada nova entrega renova esse horário**. Assim o limite
  vale por tentativa e não precisa somar todas as reentregas.
- `UPLOADED` significa "na fila". Esperar durante um pico não é falha: 6 h de fila com 10 pods equivalem a mais de 7 mil vídeos.
- Uma reentrega pode esperar na fila por mais de 45 min num backlog grande. Nesse caso raro o usuário recebe o e-mail de
  erro antes da hora, e a transição `FAILED (PROCESSING_TIMEOUT) → COMPLETED` corrige o status e libera o zip.

## Desempenho

- Consumers .NET: `PrefetchCount=16` e `ConsumerConcurrency=4` (handlers paralelos, um escopo de DI e uma transação por mensagem). A ordem não importa porque a inbox e a máquina de estados são idempotentes.
- Retry em processo curto (< 2 s nos .NET), para não segurar um slot de consumo; falhas longas (dependência fora do ar por minutos) vão para a DLQ e são reprocessadas por *shovel* manual ou pelo reconciliador.
- Evolução registrada: fila de retry com TTL (*delayed retry*) para não ocupar o consumer durante o backoff.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Publicar direto após o `SaveChanges` | Cenários 1 e 2 acima. |
| Transações distribuídas (2PC) | O RabbitMQ não participa de XA; complexidade alta. |
| Debezium/CDC lendo a outbox | Robusto, mas é mais um componente (Kafka Connect) para operar. |
| `nack(requeue=true)` + `x-delivery-limit` | Reentrega imediata, sem backoff: uma falha de segundos esgota o limite. Uma versão anterior deste ADR dizia que o `nack` não conta tentativa (43 reentregas observadas no video-api); isso não se reproduziu no RabbitMQ 4.2.9 com fila quorum e limite 3: `nack`, `reject` e queda de conexão contam igual. |
| *Exactly-once* | Não existe ponta a ponta com RabbitMQ; *at-least-once* com consumidor idempotente é o padrão de mercado. |

## Consequências

**Positivas**
- Toda requisição aceita (`202`) termina em `COMPLETED` ou `FAILED`. Nenhum vídeo fica preso sem resposta.
- O cenário "matar o worker no meio do processamento" pode ser mostrado ao vivo no vídeo de apresentação.

**Negativas / riscos**
- Latência extra de até 1 intervalo de polling da outbox (configurar 500 ms–1 s).
- As tabelas de outbox e inbox crescem; é preciso um job de limpeza (retenção de 7 dias).
