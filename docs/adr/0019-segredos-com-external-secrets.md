# ADR-0019: Entregar os segredos do Secrets Manager com o External Secrets Operator

- **Status:** Proposto
- **Data:** 2026-12-29
- **Decisores:** time FIAP X
- **Requisitos relacionados:** RNF-07 (ver [contexto e requisitos](../architecture/01-contexto-e-requisitos.md))

## Contexto

O [ADR-0013](0013-infraestrutura-aws-eks-compose.md) põe as senhas no Secrets Manager, e o system design falava em
montá-las nos pods com o driver CSI (*Secrets Store CSI*). Na implementação, apareceram três forças:

- Os serviços .NET leem a configuração de **variáveis de ambiente** (`ConnectionStrings__Postgres`, `RabbitMq__Uri`…), e o
  worker Go também (`RABBITMQ_URI`). O CSI entrega arquivos; para virar variável, ele precisa sincronizar um `Secret`
  do Kubernetes de qualquer forma.
- O `fiapx-infra-db` grava a senha de cada banco como JSON (`host`, `port`, `dbname`, `username`, `password`), mas os
  serviços esperam uma connection string pronta. Alguém precisa montar a string a partir dos campos.
- As senhas do RabbitMQ (um usuário por serviço) e do Redis são geradas pelo Terraform do `fiapx-infra-k8s` e precisam
  chegar aos pods do mesmo jeito que as do banco.

## Decisão

1. O **External Secrets Operator** (Helm, no `fiapx-infra-k8s`) roda com uma role IRSA própria, que só pode ler
   `fiapx/*` no Secrets Manager, e expõe um `ClusterSecretStore` chamado `aws-secretsmanager`.
2. Cada serviço declara, no overlay `k8s/overlays/aws`, um `ExternalSecret` (`external-secrets.io/v1`) que gera o
   `Secret` lido pelo `envFrom` do Deployment. O `target.template` monta a connection string a partir dos campos do
   `fiapx-infra-db`.
3. Segredos usados:

| Secret no Secrets Manager | Conteúdo | Quem cria |
|---|---|---|
| `fiapx/<serviço>/database` | `host`, `port`, `dbname`, `username`, `password` | `fiapx-infra-db` |
| `fiapx/<serviço>/rabbitmq` | `uri` (usuário próprio do serviço) | `fiapx-infra-k8s` (add-ons) |
| `fiapx/redis` | `connection_string` | `fiapx-infra-k8s` (add-ons) |
| `fiapx/identity-service/jwt-signing-key` | o PEM da chave RSA | IAM de workloads; o valor é gravado uma vez, à mão |
| `fiapx/notification-service/smtp` | `username`, `password`, `from` (SMTP do SES) | à mão |

4. A chave JWT é a exceção ao `envFrom`: vira um arquivo montado em `/var/run/secrets/fiapx/jwt.pem` (`0440`, com
   `fsGroup` do usuário da imagem), porque o identity lê `Auth__SigningKeyPath`.

## Alternativas consideradas

| Alternativa | Por que não |
|---|---|
| Secrets Store CSI driver | Entrega arquivos; para virar variável de ambiente ainda precisa sincronizar um `Secret`, e não monta a connection string. Exige o volume em todo pod. |
| Os serviços lerem o Secrets Manager pelo SDK | Código de AWS dentro de cada serviço, diferente do Compose local, e uma role com acesso a segredos por pod. |
| `Secret` criado pelo Terraform | A senha passaria pelo state e pelo provider Kubernetes a cada apply, e a rotação exigiria um novo apply. |

## Consequências

**Positivas**
- Os serviços continuam lendo só variáveis de ambiente, iguais no Compose e no EKS.
- Um único componente com acesso ao Secrets Manager. Os pods dos serviços não leem segredos da AWS.
- Mudar uma senha no Secrets Manager atualiza o `Secret` em até 1 h (`refreshInterval`), sem novo deploy.

**Negativas / riscos**
- O `Secret` do Kubernetes guarda o valor no etcd; o módulo EKS do Terraform liga a criptografia de secrets com KMS por padrão.
- Um pod só pega a senha nova ao reiniciar, porque as variáveis de ambiente são lidas no start.
- As permissões de Secrets Manager por serviço que o IAM de workloads também cria ficam sem uso, mas não atrapalham.

## Notas de implementação

- O RabbitMQ e o Redis do cluster são recursos `kubernetes_*` do Terraform no `fiapx-infra-k8s` (StatefulSet com
  volume gp3 e Deployment sem volume), não charts Helm. Os charts Helm são o KEDA, o External Secrets Operator e a stack
  de observabilidade ([ADR-0015](0015-observabilidade-opentelemetry.md)).
- A tabela completa, com a origem de cada segredo, está no README do `fiapx-infra-k8s`.
