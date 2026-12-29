# Roteiro do vídeo de apresentação

Entregável obrigatório: vídeo de **no máximo 10 minutos** com a documentação, a arquitetura e o projeto funcionando
([fiapx#6](https://github.com/FiapXHacka/fiapx/issues/6)). O roteiro fecha em **9:30**, com 30 s de folga para cortes.

| # | Bloco | Tempo | Acumulado | Tela |
|---|---|---|---|---|
| 1 | Problema e requisitos | 1:00 | 1:00 | README e `01-contexto-e-requisitos.md` |
| 2 | Arquitetura | 1:30 | 2:30 | Diagrama do README e `02-system-design.md` |
| 3 | Decisões principais (ADRs) | 1:30 | 4:00 | `docs/adr/` |
| 4 | Demo: fluxo feliz e escala | 3:00 | 7:00 | Postman, RabbitMQ, Grafana, `kubectl` |
| 5 | Demo: falha e notificação | 1:00 | 8:00 | Postman e Mailpit (ou caixa de e-mail) |
| 6 | Qualidade e entrega | 1:30 | 9:30 | GitHub Actions, SonarCloud, E2E |

## Antes de gravar

- **Ambiente:** o EKS, se estiver no ar, porque mostra o KEDA escalando e o API Gateway. Se não estiver, use o compose
  local (`docker compose --profile apps up -d --build --wait`): tudo funciona igual, menos o KEDA. Nesse caso, mostre o
  worker processando 2 vídeos em paralelo e cite o `ScaledObject` do `fiapx-video-processor`.
- **Postman:** importe `e2e/fiapx.postman_collection.json`. Ajuste `baseUrl` e `mailpitUrl`, e aponte `sampleFile`
  para `e2e/fixtures/sample.mp4`. Rode a coleção uma vez antes de gravar, para aquecer as imagens e conferir o ambiente.
- **Vídeos para a demo:** um vídeo real curto (1 a 2 min, para o zip ter frames suficientes) e o
  `e2e/fixtures/not-a-video.mp4` para o cenário de falha. Para a carga, a pasta "3. Carga leve" da coleção.
- **Abas abertas, na ordem:** README, `docs/adr/`, Postman, RabbitMQ Management (fila `video-processor.video-uploaded`),
  Grafana (dashboard "FIAP X - Platform" e Explore → Tempo), Mailpit, um terminal com `kubectl get pods -n fiapx -w`, GitHub
  Actions de um PR e o projeto no SonarCloud.
- **Gravação:** 1080p, fonte do editor e do terminal grande, notificações desligadas. Grave bloco a bloco e junte
  depois: é mais fácil refazer um bloco do que o vídeo inteiro.

## 1. Problema e requisitos (1:00)

> "A FIAP X tem um protótipo que recebe um vídeo, extrai um frame por segundo e devolve um zip. Ele funciona para uma
> pessoa, mas o ffmpeg roda dentro da requisição HTTP, os arquivos ficam no disco do container e não há login nem
> limite de tamanho."

- Mostrar a tabela **Diagnóstico do protótipo** (`01-contexto-e-requisitos.md`): cada problema tem a decisão que o
  resolve.
- Os requisitos do PDF: vários vídeos ao mesmo tempo, não perder requisição em pico, usuário e senha, listar status,
  notificar erro, persistência, escala, testes e CI/CD.

## 2. Arquitetura (1:30)

> "Separamos em quatro serviços, cada um no seu repositório, conversando por eventos."

- Diagrama do README: identity (login e JWT), video-api (dona do status), video-processor em Go (ffmpeg) e
  notification (e-mail).
- **O caminho do arquivo:** o vídeo vai direto do cliente para o S3 por URL pré-assinada, e o zip volta do mesmo jeito.
  Nenhum byte de vídeo passa pelas APIs.
- **O caminho do trabalho:** `video.uploaded` → fila → worker → `processed` ou `failed` → video-api atualiza o status;
  o notification avisa o usuário.
- **Infra:** EKS com dois node groups (APIs e processamento), RDS, S3, API Gateway com JWT authorizer, tudo em
  Terraform (`fiapx-infra-k8s`, `fiapx-infra-db`).

## 3. Decisões principais (1:30)

Escolher quatro ADRs e explicar em uma frase o *porquê* de cada um:

| ADR | Frase |
|---|---|
| [0005](../adr/0005-processamento-assincrono-rabbitmq.md) Processamento assíncrono | "O upload responde em milissegundos; o processamento vai para a fila e um pico vira fila, não erro." |
| [0007](../adr/0007-entrega-confiavel-outbox-inbox.md) Outbox, inbox e reconciliador | "Nenhum evento se perde se o broker cair, nenhum é aplicado duas vezes, e nenhum vídeo fica preso para sempre." |
| [0008](../adr/0008-armazenamento-s3-presigned-urls.md) S3 com URL pré-assinada | "Upload de 500 MB sem ocupar a API, e o bucket continua privado." |
| [0014](../adr/0014-escalabilidade-hpa-keda.md) HPA e KEDA | "As APIs escalam por CPU; o worker escala pelo tamanho da fila." |

Se sobrar tempo, citar o [0011](../adr/0011-autenticacao-jwt-rs256.md): JWT RS256 com JWKS, validado no gateway e em
cada serviço.

## 4. Demo: fluxo feliz e escala (3:00)

Usar a pasta **"1. Fluxo principal"** do Postman, request a request, narrando:

1. **Registrar e login** → mostrar o `accessToken`.
2. **Criar vídeo** → resposta com `uploadUrl`, que é uma URL do S3 assinada e com prazo.
3. **PUT do arquivo** direto no S3, e depois **confirmar upload** → `202` com status `UPLOADED`.
4. **Status:** `GET /videos/{id}` vai de `PROCESSING` a `COMPLETED`, com `frameCount`.
5. **Download:** `302` para a URL pré-assinada do zip; abrir o zip e mostrar os frames.

Escala (rodar a pasta **"3. Carga leve"**, com 10 vídeos, e enquanto isso):

- RabbitMQ: a fila `video-processor.video-uploaded` cresce e esvazia.
- Terminal: `kubectl get pods -n fiapx -w` mostra o KEDA criando réplicas do `video-processor` e removendo depois.
- Grafana, dashboard **FIAP X - Platform**: vídeos/min, duração p95, fila e réplicas do worker.
- Grafana Explore → Tempo: um trace ponta a ponta de um vídeo (API → fila → worker → S3 → evento → API).

## 5. Demo: falha e notificação (1:00)

Pasta **"2. Arquivo inválido"**:

1. Enviar `not-a-video.mp4`: o upload é aceito, porque o arquivo só é inspecionado no worker.
2. O status vira `FAILED` com `INVALID_VIDEO` e uma mensagem em português.
3. Mailpit (ou a caixa de e-mail, na AWS): o e-mail de falha chegou para o usuário.
4. RabbitMQ: as DLQs estão vazias. Uma falha de negócio é tratada, não descartada.

## 6. Qualidade e entrega (1:30)

- **CI de um PR:** build, testes de unidade e de integração com Testcontainers (Postgres, RabbitMQ, Redis e S3 reais),
  testes de contrato contra o AsyncAPI e testes de mutação no domínio da video-api.
- **SonarCloud:** quality gate verde, cobertura de código novo ≥ 80%.
- **E2E:** o workflow `e2e.yml` sobe a plataforma inteira com compose e roda a mesma coleção da demo a cada PR.
- **Deploy:** na `main`, depois do CI verde: imagem no ECR, scan com Trivy e `kubectl apply` no EKS. O Terraform tem
  plan no PR e apply com aprovação.
- **Fechamento (10 s):** "Tudo está nos sete repositórios da organização FiapXHacka; os links estão no README."

## Depois de gravar

- [ ] Conferir a duração (≤ 10:00) e o áudio de cada bloco.
- [ ] Publicar (YouTube não listado ou Google Drive com link aberto).
- [ ] Colocar o link no README do `fiapx`, na seção **Entregáveis do hackathon**, e marcar o item.
