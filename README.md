# MCP VPS

Servidor MCP local que administra VPS cadastradas por nome, usando OpenSSH com chave e hosts conhecidos. A comunicação MCP usa stdio. A VPS precisa de Python 3 e conexão SSH funcional.

## Preparar

```bash
cd /caminho/para/mcp-vps
python3 -m venv .venv
.venv/bin/python -m pip install -e .
cp config.example.toml servers.toml
```

Edite `servers.toml` para cadastrar servidores, porta SSH, usuário, caminho da chave e as opções permitidas. Os endereços, nomes e caminhos no exemplo são fictícios. O exemplo usa `dnf` para AlmaLinux. Para Ubuntu ou Debian, use `package_manager = "apt"` e informe os nomes de pacotes disponíveis nessa distribuição. A instalação requer root ou `sudo` sem interação.

Valide a chave do servidor e a conexão SSH antes de usar o MCP.

```bash
ssh -p 2222 -i ~/.ssh/chave_exemplo usuario@192.0.2.10
```

Se a chave tiver frase secreta, carregue-a no `ssh-agent` antes de iniciar o cliente MCP. O processo usa `BatchMode`.

## Conectar ao Codex

```bash
codex mcp add vps --env VPS_MCP_CONFIG="$(pwd)/servers.toml" -- "$(pwd)/.venv/bin/python" -m mcp_vps
```

Execute esse comando dentro da pasta do projeto. Reinicie a sessão do cliente para carregar o servidor.

## Ferramentas

- `cadastrar_servidor` salva nome, endereço, usuário, porta e caminho local da chave SSH para uso nas próximas sessões. Não substitui servidores existentes nem armazena a chave privada. Os cadastros ficam em um arquivo `.servers.json` ao lado do arquivo de configuração, ignorado pelo Git. A chave do host SSH deve ser validada separadamente antes da primeira conexão. O cadastro inicial não habilita pacotes, serviços ou projetos; essas permissões continuam sendo configuradas no TOML.
- `preparar_chave_ssh` cria uma chave Ed25519 local sem frase secreta e instala a parte pública na VPS usando a senha de uma variável em arquivo local no diretório da configuração. Requer `ssh-copy-id` e identidade do host previamente validada no `known_hosts`; uma chave de host alterada é recusada. A chave privada fica em `.mcp-vps-keys/`, com diretório protegido, e o caminho é salvo somente após autenticação bem-sucedida. Proteja o computador e o arquivo de credenciais.
- `listar_servidores` e `estado_servidor` mostram servidores e recursos.
- `estado_rede` lista portas, endereços e rotas existentes.
- `ler_arquivo` e `gravar_arquivo` trabalham sob as raízes de `file_roots`. Ao alterar um arquivo, passe o SHA-256 retornado pela leitura anterior. Um backup é criado no mesmo diretório antes da substituição.
- `instalar_pacotes` aceita os pacotes listados em `packages`.
- `servico` atua nos nomes em `services`, com ações explícitas.
- `compose` consulta ou executa `up -d` em diretórios cadastrados em `projects`. A publicação de portas e os endereços de escuta vêm do arquivo Compose administrado pelo usuário.
- `git` usa repositórios cadastrados em `git_repositories`, cada um com `path` absoluto e `url` exata. Ações: `clone` (destino inexistente e branch obrigatória), `status`, `buscar` e `publicar` (branch obrigatória). A publicação busca a origem e troca/atualiza a branch somente por fast-forward, recusando alterações locais e histórico divergente. Arquivos ignorados não são sobrescritos. Ela não cria commits nem executa Docker. O SSH da VPS precisa ter acesso ao repositório.
- `verificar_conexao` verifica uma porta TCP de uma VPS cadastrada para outra. Configure `private_host` para selecionar o endereço privado.
- `abrir_tunel` abre uma porta local em 127.0.0.1 através do gateway para outro servidor cadastrado. `fechar_tunel` encerra esse encaminhamento temporário; ele também fecha quando o servidor MCP termina. O túnel atende ao computador local e não estabelece uma VPN permanente entre as VPS.

Para interligar VPS de forma persistente, cadastre ambas e configure uma rede privada do provedor ou WireGuard. Para WireGuard, instale `wireguard-tools`, configure endereços, rotas e pares nos arquivos apropriados e cadastre o serviço `wg-quick@wg0`. Gere e mantenha chaves privadas exclusivamente nas VPS conforme a documentação do WireGuard. As regras de rede precisam permitir a porta necessária para cada par. O MCP pode gravar configuração nos diretórios autorizados, controlar o serviço e verificar conexões TCP entre endereços cadastrados.

A identidade e as permissões SSH definem o alcance das operações.

## Caddy e HTTPS

A ferramenta `caddy` gerencia um contêiner por VPS cadastrada. Requer Linux, Python 3, Docker instalado e permissão do usuário SSH para executar Docker. A instalação usa rede do host e a imagem `caddy:2`. Os diretórios e volumes `mcp-vps-caddy-data` e `mcp-vps-caddy-config` preservam configuração e certificados. O diretório `/opt/mcp-vps-caddy` precisa ser gravável pelo usuário SSH. A instalação interrompe caso encontre o diretório ou contêiner já existentes.

- `instalar` prepara o contêiner na VPS selecionada.
- `adicionar` recebe `dominio` e `destino` no formato `host:porta`. Exemplo: `app.exemplo.com` e `127.0.0.1:3000`. Com rede do host, o destino deve ser acessível a partir da própria VPS. O nome de um contêiner em rede Docker isolada não é resolvido automaticamente.
- `listar`, `remover`, `validar` e `verificar` consultam ou alteram a configuração. `verificar` estabelece uma conexão TLS local e valida o certificado público para o domínio.

Aponte os registros DNS do domínio para a VPS e permita acesso externo às portas TCP 80 e 443. O Caddy solicita e renova certificados automaticamente. A emissão pode demorar e depende do DNS e da rede. A remoção de um domínio não apaga certificados ou volumes. Não altere manualmente o Caddyfile nem `domains.json`, pois são gerenciados em conjunto pelo MCP. Reinicie o cliente MCP após atualizar o projeto para carregar a ferramenta.
