# Documentação técnica

## Requisitos

- Python 3.10 ou superior.
- Nginx para servir a interface e encaminhar `/api/` ao servidor financeiro.
- Rede privada ou um proxy reverso autenticado. A API não implementa autenticação.

## Estrutura do repositório

- `web/`: páginas e arquivos públicos servidos pelo Nginx.
- `web/css/`: estilos separados por tela.
- `src/finance_app/server.py`: API, persistência e servidor HTTP.
- `finance_app_server.py`: entrypoint compatível para iniciar o servidor.
- `config/.env.example`: exemplo de configuração local.
- `deploy/nginx/nginx.conf`: configuração do Nginx.
- `deploy/backup/finance.conf.example`: exemplo de configuração para backup externo.
- `tests/`: testes unitários.

Os dados financeiros (`finance.db`, `investments.json` e `fixed_income.json`) ficam
fora de `web/` e são ignorados pelo Git. Use um volume persistente para esses dados
em implantações com contêineres. O Nginx deve montar **somente** `web/` como raiz
de documentos.

## Instalação e execução local

No PowerShell, na raiz do repositório:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r requirements-dev.txt
$env:FINANCE_DB_PATH = (Join-Path $PWD 'finance.db')
python finance_app_server.py
```

O servidor usa somente variáveis de ambiente do processo; ele não lê arquivos
`.env` diretamente e não depende de `python-dotenv`. A API
escuta na porta `8001`.

Para manter os três arquivos juntos, defina `FINANCE_DATA_DIR` com um diretório
existente, gravável e fora de `web/`. A API testa a criação de um temporário ao
iniciar. Os JSON são substituídos atomicamente no diretório de destino.
`FINANCE_DB_PATH` tem prioridade somente para o SQLite. Sem as duas variáveis,
os três arquivos ficam na raiz do projeto. Alterar o caminho não migra os dados.
Um diretório vazio pode resultar em um novo banco. Confira o conteúdo antes
de iniciar a aplicação em produção.

## Ambiente local com Docker Compose

Na raiz do projeto, com Docker Compose v2 e contêineres Linux, execute:

```sh
docker compose -f infra/compose.yaml up -d --build --wait
docker compose -f infra/compose.yaml ps
```

Abra [o dashboard local](http://127.0.0.1:8085/dashboard.html). Se a porta
estiver ocupada, defina `FINANCE_PORT` antes de iniciar. No PowerShell, use
`$env:FINANCE_PORT = "18085"`. A publicação fica restrita ao próprio host.
O Nginx serve as páginas e encaminha `/api/` para `finance-api:8001` pela rede
interna. A API executa com UID e GID 10001 e usa o volume nomeado
`homelab-finance-local_finance_data` em `/data`. O volume começa vazio e
independe do banco na raiz do repositório.

Para parar sem apagar os dados, use `docker compose -f infra/compose.yaml down`.
Reconstrua as imagens após alterações no código ou nas páginas. Ao adicionar
um arquivo necessário ao runtime, inclua-o na lista permitida em
[`.dockerignore`](../.dockerignore). Nenhum clone é montado nos contêineres.

Para testar de forma isolada, execute `python tests/smoke_compose.py`.
O teste usa um projeto exclusivo, uma porta dinâmica e um volume temporário.
Verifica os arquivos da interface, grava registros fictícios pela API, recria
os dois contêineres e compara as leituras. Também verifica os bloqueios de
arquivos privados e a recuperação após troca do IP da API. Ao final remove
os recursos do teste.

### Saúde da aplicação

A API inicializa o SQLite ao iniciar o processo. A consulta
`GET /api/health` abre o banco em modo somente leitura e confere as colunas
esperadas de `months` e `housing_costs` sem ler registros. Retorna HTTP 200
com `{"ok": true}` em caso de sucesso ou HTTP 503 com `{"ok": false}` se a
consulta falhar. Essa verificação não avalia a integridade completa do banco,
a capacidade de gravação ou o conteúdo dos JSON.

O Compose local aguarda a saúde da API antes de iniciar o Nginx. A imagem
web testa a página do dashboard e o endpoint pelo proxy a cada cinco
segundos. Após três falhas consecutivas fora do período inicial, o Docker
marca o serviço como `unhealthy`. Esse estado por si só não reinicia a API.
O Nginx usa o DNS interno do Docker (`127.0.0.11`) com cache de dois segundos
para reencontrar a API quando ela volta com outro IP. O limite de dois segundos
para estabelecer a conexão evita uma espera longa ao tentar o endereço antigo.
Esse limite não se aplica à duração de uma importação já em andamento.

Para conferir pelo host, consulte `http://127.0.0.1:8085/api/health` ou ajuste
a porta conforme `FINANCE_PORT`. Use `docker compose -f infra/compose.yaml ps`
para ver a saúde dos dois serviços.

## Implantação no Raspberry Pi

O ambiente existente usa o Compose de `automation/dc-local`. O Compose local
não substitui essa pilha. Os healthchecks das novas imagens só entram em
produção quando elas forem adotadas. A futura migração para o diretório persistente do
host exige ajustar o proprietário para 10001:10001 e remover o caminho antigo
de `FINANCE_DB_PATH`. Consulte o [plano de deploy](PLANO_DEPLOY.md) antes da troca.

## Persistência e importações

O SQLite guarda lançamentos e registros de moradia. A tela de lançamentos grava
pela API; o dashboard consulta os mesmos dados. A importação da planilha de
moradia é processada no navegador e envia apenas os valores mensais extraídos.
Abas identificadas como dados de apartamento, moradia ou condomínio recebem o
rótulo histórico correspondente: aluguel até abril de 2020, condomínio mais
aluguel de maio de 2020 até abril de 2026 e condomínio mais parcela do
apartamento a partir de maio de 2026.

A carteira importa planilhas `.xlsx` ou `.csv` e persiste operações em
`investments.json`. Os relatórios consolidados em PDF são processados no navegador
e os snapshots extraídos são persistidos em `fixed_income.json`. Esses arquivos
são dados privados, não devem ser servidos pelo Nginx nem versionados.

O modo demonstração pode ser acessado por
`http://<servidor>/dashboard.html?demo=1`; ele usa valores fictícios e não grava
nem consulta dados financeiros pela API.

## Backup

`deploy/backup/finance.conf.example` é um exemplo para o script de backup mantido
fora deste repositório. Copie-o para `/etc/finance-backup.conf` no host e ajuste
o remote do `rclone`, o nome do contêiner e o caminho do banco conforme o ambiente.
Não versione a configuração local nem credenciais do `rclone`.

### Backup completo e recuperação

O novo formato exige os dois arquivos do repositório `automation`. No host com
Python 3, execute a partir de `raspberry-scripts/scripts-bin/` após validar
o fluxo isoladamente. Preserve a configuração existente. A instalação abaixo
atualiza apenas os componentes do backup.

```bash
sudo install -m 644 finance_archive.py /usr/local/bin/finance_archive.py
sudo install -m 755 finance_backup.sh /usr/local/bin/finance_backup.sh
```

O script usa a API de backup do SQLite e inclui os dois JSON e um manifesto.
As leituras são sequenciais. Suspenda as gravações para obter um ponto de
recuperação comum antes de uma migração. O ZIP não é criptografado pelo
script. Restrinja o acesso ao destino remoto e ao diretório local.

O script testa a restauração antes do envio, compara o conteúdo baixado com o
ZIP original e mantém a última cópia confirmada em `BACKUP_DIR/finance-latest.zip`.
A retenção remota abrange os padrões `finance-*.zip` e `finance-*.db.gz`
no primeiro nível da pasta configurada. Reserve essa pasta para o Finance.
O diagnóstico do MCP usa a data da cópia local. Verifique também o log do
cron para identificar falhas na limpeza remota.

Para testar uma cópia remota, use o usuário com acesso ao rclone e defina
`REMOTE_FILE` com o caminho completo do ZIP registrado no log. Use um
diretório privado fora da aplicação.

```bash
set -e
umask 077
work=$(mktemp -d)
rclone copyto "${REMOTE_FILE:?Informe o caminho remoto}" "$work/backup.zip"
python3 /usr/local/bin/finance_archive.py restore "$work/backup.zip" "$work/dados"
```

O destino da restauração deve ser novo. O utilitário valida os nomes, o
manifesto, a estrutura dos JSON, as tabelas e o `integrity_check`. Confira
avisos de arquivos ausentes e compare os registros e totais com a origem
em ambiente privado. Remova as cópias temporárias após a conferência.
Backups antigos `.db.gz` contêm somente o SQLite e precisam ser descompactados
com gzip em outro diretório.

## Validação de desenvolvimento

```powershell
python -m unittest discover -s tests
python -m ruff check src tests finance_app_server.py release_images.py release_version.py
python -m ruff format --check src tests finance_app_server.py release_images.py release_version.py
python -m pylint src tests release_images.py release_version.py
pre-commit install
pre-commit run --all-files
```

Os hooks executam Ruff, Pylint e os testes unitários antes do commit.

## Integração contínua

O [workflow de CI](../.github/workflows/ci.yaml) executa em pushes para
`develop`, `main` e `staging`, em pull requests destinados à `main` e por acionamento
manual. O primeiro job usa Python 3.13 para verificar lint, formatação,
testes unitários e a configuração dos dois arquivos Compose.

Após essa validação, dois jobs independentes constroem a API e o dashboard
para Linux AMD64 e ARM64. O job ARM64 usa QEMU no runner AMD64. Cada job
confere a arquitetura das imagens usadas pelos contêineres antes de testar
o proxy, a persistência e a recuperação da API. Uma falha em qualquer
arquitetura reprova a CI. Os jobs de teste têm acesso de leitura ao repositório.
Somente o job de release em push na `main` recebe permissões para gravar
pacotes e criar tags e releases. Nenhum job acessa o Raspberry Pi.

Para reproduzir a validação em Linux com Bash, Compose, Buildx e Python,
execute os comandos abaixo na raiz. Ao testar uma arquitetura diferente
da máquina, configure a emulação antes de iniciar.

```bash
bash tests/check_compose.sh
DOCKER_DEFAULT_PLATFORM=linux/amd64 python3 tests/smoke_compose.py
FINANCE_TEST_QEMU=1 DOCKER_DEFAULT_PLATFORM=linux/arm64 python3 tests/smoke_compose.py
```

O segundo teste acima presume emulação ARM64 em um host AMD64. Em ARM64
nativo, omita `FINANCE_TEST_QEMU=1`. Essa variável adiciona
`infra/compose.qemu.yaml` ao teste e amplia o período inicial da API para
20 segundos, o limite de cada verificação para 12 segundos e a espera do
Compose para 120 segundos. A verificação HTTP e as três tentativas da imagem
continuam em uso. Em caso de falha, consulte o estado dos serviços, os logs
e o histórico dos healthchecks antes do traceback no GitHub Actions.

O [Compose do GHCR](../infra/compose.ghcr.yaml) é uma referência para a
migração. A variável obrigatória `FINANCE_IMAGE_TAG` seleciona a mesma versão
para os dois serviços. O diretório do host vem de `FINANCE_DATA_HOST_DIR`
e usa por padrão `/home/dalves/homelab-data/finance`. Ele precisa existir e
permitir escrita pelo UID 10001. A validação inicial usa `docker compose config`.
Não execute `up` com esse arquivo no servidor enquanto a pilha antiga estiver ativa,
pois os nomes dos contêineres e a porta 8085 são compartilhados.

## Publicação no GHCR

O [workflow de release](../.github/workflows/release.yaml) recebe as imagens
testadas na mesma execução da CI. Um push na `main` usa o título do PR
mesclado nesse SHA ou, em push direto, o assunto do último commit do push.
A primeira versão elegível é `v1.0.0`. Depois disso, vale a maior tag
semântica estável do repositório.

| Exemplo de título | Resultado partindo de v1.2.3 |
| --- | --- |
| `fix(api): corrigir importação` | `v1.2.4` |
| `feat: adicionar relatório` | `v1.3.0` |
| `feat(api)!: alterar contrato` ou `fix!: alterar formato` | `v2.0.0` |
| `docs: atualizar guia`, `ci: ajustar testes` ou merge sem título elegível | Sem versão |

Os arquivos TAR dos jobs da `main` ficam disponíveis por três dias. Cada
arquivo contém a API e o Nginx de uma arquitetura. A publicação carrega os
arquivos sem reconstruir as imagens, verifica arquitetura e revisão, envia
as imagens candidatas e monta um índice por pacote.

- `ghcr.io/douglasdalves/homelab-finance-api`
- `ghcr.io/douglasdalves/homelab-finance-web`

A tag Git anotada reserva os dois digests. A promoção confere os dois
destinos antes de escrever as tags de versão. Em seguida, um runner hospedado
inicia o Compose do GHCR com um diretório temporário e verifica
`/api/health` e `/dashboard.html` pela porta 8085. A GitHub Release só é criada
depois desse teste. As notas incluem o SHA, os dois digests e o aviso de
migração. Descreva requisitos específicos de migração no PR e na documentação.

Se a publicação parar, podem existir uma tag Git e imagens parciais no GHCR.
Use a GitHub Release como sinal de disponibilidade do par. Se a `main` ainda
apontar para o mesmo commit, reexecute o job que falhou. Uma reserva existente
reutiliza os digests originais e uma tag divergente interrompe a promoção.
Se os artefatos expirarem, reexecute todos os jobs. Uma release já publicada
é ignorada. Não altere manualmente as tags de versão no registro.
