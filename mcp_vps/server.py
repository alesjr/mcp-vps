"""Ferramentas MCP de administração por OpenSSH para servidores cadastrados."""

from __future__ import annotations

import atexit
import fcntl
import ipaddress
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import tomllib
from pathlib import Path

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("mcp-vps")
CONFIG_PATH = Path(os.environ.get("VPS_MCP_CONFIG", Path(__file__).resolve().parent.parent / "config.toml")).expanduser()
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@+-]*$")
OUTPUT_LIMIT = 128_000
TUNNELS: dict[int, tuple[subprocess.Popen, object]] = {}

# This fixed program executes on the selected VPS. It receives only JSON data.
REMOTE = r'''
import hashlib, json, os, pathlib, shutil, socket, subprocess, sys, tempfile
p = json.load(sys.stdin)
def result(data):
    print(json.dumps(data, ensure_ascii=False))
def run(args, timeout=120):
    r = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    return {"exit_code":r.returncode, "stdout":r.stdout[-128000:], "stderr":r.stderr[-128000:]}
def path_in_roots(path, roots):
    if not isinstance(path, str) or not path.startswith("/") or ".." in pathlib.PurePosixPath(path).parts:
        raise ValueError("O caminho precisa ser absoluto e não pode conter '..'.")
    candidate = os.path.realpath(path)
    for root in roots:
        root = os.path.realpath(root)
        if os.path.commonpath([candidate, root]) == root:
            return candidate
    raise ValueError("Caminho fora das raízes configuradas.")
def digest(data): return hashlib.sha256(data).hexdigest()
try:
    op = p["op"]
    if op == "status":
        result({"hostname":socket.gethostname(), "kernel":run(["uname","-srmo"]),
                "disk":run(["df","-h","/"]), "memory":run(["free","-h"]),
                "uptime":run(["uptime","-p"])})
    elif op == "network":
        result({"listening":run(["ss","-lntup"]), "addresses":run(["ip","-br","address"]),
                "routes":run(["ip","route","show"])})
    elif op == "read":
        path=path_in_roots(p["path"],p["roots"])
        with open(path,"rb") as f: data=f.read(1048577)
        if len(data)>1048576: raise ValueError("Arquivo excede 1 MiB.")
        result({"path":path,"content":data.decode("utf-8"),"sha256":digest(data)})
    elif op == "write":
        path=path_in_roots(p["path"],p["roots"])
        parent=os.path.dirname(path)
        if not os.path.isdir(parent): raise ValueError("Diretório de destino inexistente.")
        exists=os.path.exists(path)
        if exists and not os.path.isfile(path): raise ValueError("Destino não é arquivo regular.")
        old=None
        if exists:
            with open(path,"rb") as f: old=f.read(1048577)
            if len(old)>1048576: raise ValueError("Arquivo excede 1 MiB.")
            if not p.get("expected_sha256") or digest(old)!=p["expected_sha256"]:
                raise ValueError("Arquivo existente exige SHA-256 correspondente ao conteúdo atual.")
        elif p.get("expected_sha256"):
            raise ValueError("Arquivo não existe, mas uma versão anterior foi informada.")
        data=p["content"].encode("utf-8")
        if len(data)>1048576: raise ValueError("Conteúdo excede 1 MiB.")
        fd,tmp=tempfile.mkstemp(prefix=".mcp-vps-",dir=parent)
        backup=None
        try:
            with os.fdopen(fd,"wb") as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            if exists:
                st=os.stat(path); os.chmod(tmp,st.st_mode & 0o777); os.chown(tmp,st.st_uid,st.st_gid)
                backup=path+".mcp-vps."+digest(old)[:12]+".bak"
                if not os.path.exists(backup):
                    shutil.copy2(path,backup)
            else:
                os.chmod(tmp,0o600)
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        result({"path":path,"sha256":digest(data),"backup":backup})
    elif op == "packages":
        if p["manager"]=="apt":
            args=["apt-get","install","-y","--no-install-recommends"]+p["packages"]
        else:
            args=["dnf","install","-y"]+p["packages"]
        if os.geteuid()!=0: args=["sudo","-n"]+args
        result(run(args,900))
    elif op == "service":
        args=["systemctl",p["action"],"--",p["service"]]
        if p["action"]!="status" and os.geteuid()!=0: args=["sudo","-n"]+args
        result(run(args,180))
    elif op == "compose":
        project=path_in_roots(p["path"],[p["path"]])
        if not os.path.isdir(project): raise ValueError("Diretório do projeto inexistente.")
        args=["docker","compose","--project-directory",project]
        args+=["ps","--format","json"] if p["action"]=="status" else ["up","-d"]
        if os.geteuid()!=0 and p.get("sudo"): args=["sudo","-n"]+args
        result(run(args,900))
    elif op == "git":
        path = p["path"]
        if not isinstance(path, str) or not path.startswith("/") or ".." in pathlib.PurePosixPath(path).parts:
            raise ValueError("Caminho do repositório inválido.")
        action, url, branch = p["action"], p["url"], p.get("branch", "")
        if action not in ("clone", "status", "buscar", "publicar"):
            raise ValueError("Ação Git inválida.")
        if action in ("clone", "publicar"):
            if not branch or branch.startswith("-") or subprocess.run(
                ["git", "check-ref-format", "--branch", branch], capture_output=True
            ).returncode:
                raise ValueError("Branch inválida.")
        os.environ["GIT_TERMINAL_PROMPT"] = "0"
        if action == "clone":
            if os.path.lexists(path): raise ValueError("Destino já existe; clone recusado.")
            result(run(["git", "clone", "--branch", branch, "--", url, path], 900))
        else:
            base = ["git", "-C", path]
            origin = run(base + ["remote", "get-url", "origin"])
            if origin["exit_code"] or origin["stdout"].strip() != url:
                raise ValueError("A origem do repositório não corresponde à configuração.")
            if action == "status":
                result(run(base + ["status", "--short", "--branch"]))
            elif action == "buscar":
                result(run(base + ["fetch", "--", "origin"], 900))
            else:
                state = run(base + ["status", "--porcelain", "--untracked-files=all"])
                if state["exit_code"]: result(state); sys.exit(0)
                if state["stdout"]: raise ValueError("Repositório contém alterações locais; publicação recusada.")
                fetched = run(base + ["fetch", "--", "origin"], 900)
                if fetched["exit_code"]: result(fetched); sys.exit(0)
                remote_ref = "refs/remotes/origin/" + branch
                if run(base + ["show-ref", "--verify", "--quiet", remote_ref])["exit_code"]:
                    raise ValueError("Branch remota não encontrada.")
                local_ref = "refs/heads/" + branch
                exists = run(base + ["show-ref", "--verify", "--quiet", local_ref])["exit_code"] == 0
                if exists:
                    compatible = run(base + ["merge-base", "--is-ancestor", local_ref, remote_ref])
                    if compatible["exit_code"]: raise ValueError("Branch local divergiu da remota; publicação recusada.")
                    switched = run(base + ["switch", "--no-overwrite-ignore", "--", branch])
                else:
                    switched = run(base + ["switch", "--no-overwrite-ignore", "--track", "-c", branch, "--", "origin/" + branch])
                if switched["exit_code"]: result(switched); sys.exit(0)
                result(run(base + ["merge", "--ff-only", "--no-overwrite-ignore", remote_ref], 900))
    elif op == "caddy":
        import fcntl, re, ssl
        root = pathlib.Path('/opt/mcp-vps-caddy')
        action = p['action']
        domain = p.get('domain', '')
        upstream = p.get('upstream', '')
        if action not in ('instalar', 'adicionar', 'remover', 'listar', 'verificar', 'validar'):
            raise ValueError('Ação Caddy inválida.')
        if domain and (len(domain) > 253 or not re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', domain)):
            raise ValueError('Domínio inválido.')
        if action in ('adicionar', 'remover', 'verificar') and not domain:
            raise ValueError('Informe um domínio válido.')
        if action == 'adicionar':
            match = re.fullmatch(r'([a-zA-Z0-9][a-zA-Z0-9.-]*):(\d{1,5})', upstream)
            if not match or not 1 <= int(match.group(2)) <= 65535:
                raise ValueError('Destino deve ser host:porta.')
        def docker(*args):
            return run(['docker', *args], 900)
        def checked(*args):
            response = docker(*args)
            if response['exit_code']: raise ValueError(response['stderr'] or response['stdout'])
            return response
        if action == 'instalar':
            existing = docker('inspect', 'mcp-vps-caddy')
            if existing['exit_code'] == 0:
                raise ValueError('Contêiner mcp-vps-caddy já existe. Verifique sua configuração antes de reutilizá-lo.')
            if root.exists(): raise ValueError('Diretório Caddy já existe. Instalação interrompida para preservar dados.')
            for port in (80, 443):
                with socket.socket() as probe:
                    try: probe.bind(('0.0.0.0', port))
                    except OSError: raise ValueError('Porta %s já está em uso.' % port)
            root.mkdir(mode=0o700, parents=True)
            (root / 'Caddyfile').write_text('http://localhost:2016 {\n    respond "Caddy pronto"\n}\n')
            checked('run', '-d', '--name', 'mcp-vps-caddy', '--restart', 'unless-stopped', '--network', 'host', '-v', str(root)+':/etc/caddy', '-v', 'mcp-vps-caddy-data:/data', '-v', 'mcp-vps-caddy-config:/config', 'caddy:2')
            time_check = docker('inspect', '--format', '{{.State.Running}}', 'mcp-vps-caddy')
            if time_check['exit_code'] or time_check['stdout'].strip() != 'true':
                raise ValueError('Caddy não iniciou. Verifique docker logs mcp-vps-caddy e preserve seus dados.')
            result({'message':'Caddy iniciado', 'disk':run(['df','-h','/'])})
        else:
            if not (root / 'Caddyfile').is_file(): raise ValueError('Caddy não instalado pelo MCP nesta VPS.')
            with open(root / '.lock', 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                config = root / 'Caddyfile'
                old = config.read_text()
                marker = root / 'domains.json'
                domains = json.loads(marker.read_text()) if marker.exists() else {}
                if action == 'listar': result({'domains':domains})
                elif action == 'validar': result(checked('exec','mcp-vps-caddy','caddy','validate','--config','/etc/caddy/Caddyfile','--adapter','caddyfile'))
                elif action == 'verificar':
                    if domain not in domains: raise ValueError('Domínio não cadastrado.')
                    with socket.create_connection(('127.0.0.1',443),timeout=10) as conn:
                        with ssl.create_default_context().wrap_socket(conn,server_hostname=domain) as tls:
                            result({'domain':domain,'certificate':tls.getpeercert(),'tls_version':tls.version()})
                else:
                    if action == 'adicionar':
                        if domain in domains: raise ValueError('Domínio já cadastrado.')
                        domains[domain] = upstream
                    else:
                        if domain not in domains: raise ValueError('Domínio não cadastrado.')
                        del domains[domain]
                    new = 'http://localhost:2016 {\n    respond "Caddy pronto"\n}\n' + ''.join('\n%s {\n    reverse_proxy %s\n}\n' % (d, u) for d,u in sorted(domains.items()))
                    candidate = root / 'Caddyfile.pending'
                    candidate.write_text(new)
                    try:
                        checked('exec','mcp-vps-caddy','caddy','validate','--config','/etc/caddy/Caddyfile.pending','--adapter','caddyfile')
                        os.replace(candidate,config)
                        try: checked('exec','mcp-vps-caddy','caddy','reload','--config','/etc/caddy/Caddyfile','--adapter','caddyfile')
                        except Exception:
                            config.write_text(old)
                            docker('exec','mcp-vps-caddy','caddy','reload','--config','/etc/caddy/Caddyfile','--adapter','caddyfile')
                            raise
                        marker.write_text(json.dumps(domains, ensure_ascii=False, indent=2))
                    finally:
                        if candidate.exists(): candidate.unlink()
                    result({'domains':domains, 'message':'Configuração aplicada. A emissão do certificado pode levar alguns instantes.'})
    elif op == "peer":
        try:
            with socket.create_connection((p["address"],p["port"]),timeout=5):
                result({"reachable":True,"address":p["address"],"port":p["port"]})
        except OSError as e:
            result({"reachable":False,"address":p["address"],"port":p["port"],"error":str(e)})
    else:
        raise ValueError("Operação desconhecida.")
except Exception as e:
    result({"error":str(e)})
    sys.exit(1)
'''


def _servers() -> dict:
    with CONFIG_PATH.open("rb") as stream:
        config = tomllib.load(stream)
    servers = config.get("servers", {})
    if not isinstance(servers, dict):
        raise ValueError("Tabela [servers] inválida.")
    registry = CONFIG_PATH.with_name(CONFIG_PATH.name + ".servers.json")
    if registry.exists():
        with registry.open(encoding="utf-8") as stream:
            extra = json.load(stream)
        if not isinstance(extra, dict) or servers.keys() & extra.keys():
            raise ValueError("Cadastro adicional inválido ou com nomes duplicados.")
        servers.update(extra)
    return servers


def _server(alias: str) -> dict:
    servers = _servers()
    if alias not in servers or not NAME.fullmatch(alias):
        raise ValueError("Servidor não cadastrado.")
    server = servers[alias]
    host = server.get("host", "")
    user = server.get("user", "")
    port = server.get("port", 22)
    if not isinstance(host, str) or not host or host.startswith("-") or any(c.isspace() for c in host):
        raise ValueError("Host inválido.")
    if not isinstance(user, str) or not NAME.fullmatch(user):
        raise ValueError("Usuário SSH inválido.")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Porta SSH inválida.")
    return server


def _ssh_base(alias: str) -> tuple[dict, list[str]]:
    server = _server(alias)
    command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
               "-o", "ConnectTimeout=10", "-p", str(server.get("port", 22))]
    key_registry = CONFIG_PATH.with_name(CONFIG_PATH.name + ".keys.json")
    keys = json.loads(key_registry.read_text(encoding="utf-8")) if key_registry.exists() else {}
    key = keys.get(alias) or server.get("identity_file")
    if key:
        command += ["-o", "IdentitiesOnly=yes", "-i", str(Path(key).expanduser())]
    return server, command


def _invoke(alias: str, payload: dict, timeout: int = 930) -> dict:
    server, command = _ssh_base(alias)
    command += ["--", f'{server["user"]}@{server["host"]}', "python3 -c " + shlex.quote(REMOTE)]
    process = subprocess.run(command, input=json.dumps(payload), capture_output=True, text=True, timeout=timeout)
    if process.returncode != 0:
        try:
            detail = json.loads(process.stdout)
        except json.JSONDecodeError:
            detail = {"error": process.stderr[-OUTPUT_LIMIT:] or "Falha na conexão SSH."}
        return {"ok": False, **detail}
    try:
        response = json.loads(process.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": "A resposta remota não é JSON.", "stderr": process.stderr[-OUTPUT_LIMIT:]}
    return {"ok": response.get("exit_code", 0) == 0, **response}


def _choices(server: dict, key: str) -> list[str]:
    values = server.get(key, [])
    if not isinstance(values, list) or any(not isinstance(v, str) or not NAME.fullmatch(v) for v in values):
        raise ValueError(f"Lista {key} inválida no arquivo de configuração.")
    return values


@mcp.tool()
def listar_servidores() -> list[dict]:
    """Lista aliases e endereços das VPS cadastradas."""
    return [{"alias": alias, "host": _server(alias)["host"], "user": _server(alias)["user"],
             "port": _server(alias).get("port", 22)} for alias in _servers()]


@mcp.tool()
def cadastrar_servidor(nome: str, host: str, usuario: str, porta: int = 22,
                       chave_ssh: str = "") -> dict:
    """Cadastra uma VPS sem sobrescrever cadastros; a chave privada permanece no computador local."""
    if not isinstance(nome, str) or not NAME.fullmatch(nome):
        raise ValueError("Nome de servidor inválido.")
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]*", host):
        raise ValueError("Host inválido.")
    if not isinstance(usuario, str) or not NAME.fullmatch(usuario):
        raise ValueError("Usuário SSH inválido.")
    if type(porta) is not int or not 1 <= porta <= 65535:
        raise ValueError("Porta SSH inválida.")
    if not isinstance(chave_ssh, str) or any(ord(c) < 32 for c in chave_ssh):
        raise ValueError("Caminho da chave SSH inválido.")
    registry = CONFIG_PATH.with_name(CONFIG_PATH.name + ".servers.json")
    lock = registry.with_name(registry.name + ".lock")
    with lock.open("a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if nome in _servers():
            raise ValueError("Servidor já cadastrado; substituição recusada.")
        extra = json.loads(registry.read_text(encoding="utf-8")) if registry.exists() else {}
        entry = {"host": host, "user": usuario, "port": porta}
        if chave_ssh:
            entry["identity_file"] = chave_ssh
        extra[nome] = entry
        fd, tmp = tempfile.mkstemp(prefix=".mcp-vps-servers-", dir=registry.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(extra, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, registry)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return {"ok": True, "servidor": nome, "aviso": "Valide a chave do servidor SSH antes de conectar."}


def _ssh_host_is_known(host: str, port: int) -> bool:
    lookup = host if port == 22 else f"[{host}]:{port}"
    return subprocess.run(["ssh-keygen", "-F", lookup], capture_output=True).returncode == 0


@mcp.tool()
def preparar_chave_ssh(servidor: str, arquivo_env: str, variavel_senha: str) -> dict:
    """Cria chave local e instala a pública via senha de arquivo local; exige host SSH previamente validado."""
    server = _server(servidor)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", arquivo_env) or arquivo_env in (".", ".."):
        raise ValueError("Informe apenas o nome do arquivo de credenciais no diretório de configuração.")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variavel_senha):
        raise ValueError("Nome de variável inválido.")
    env_path = CONFIG_PATH.parent / arquivo_env
    if env_path.is_symlink() or not env_path.is_file():
        raise ValueError("Arquivo de credenciais não encontrado ou é link simbólico.")
    password = None
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if '=' not in line or line.lstrip().startswith('#'):
            continue
        name, value = line.split('=', 1)
        if name.strip() == variavel_senha:
            parsed = shlex.split(value, comments=True)
            password = parsed[0] if len(parsed) == 1 else None
    if not password or '\n' in password or '\r' in password:
        raise ValueError("Senha ausente ou inválida no arquivo local.")
    host, port = server['host'], server.get('port', 22)
    if not _ssh_host_is_known(host, port):
        return {"ok": False, "error": "Identidade SSH não cadastrada; confirme a chave do host antes de continuar."}
    key_dir = CONFIG_PATH.parent / '.mcp-vps-keys'
    if key_dir.is_symlink():
        raise ValueError("Diretório de chaves não pode ser link simbólico.")
    key_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(key_dir, 0o700)
    key = key_dir / servidor
    if key.is_symlink() or Path(str(key) + '.pub').is_symlink():
        raise ValueError("Arquivos de chave não podem ser links simbólicos.")
    if not key.exists():
        created = subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], capture_output=True, text=True, timeout=30)
        if created.returncode:
            return {"ok": False, "error": "Não foi possível criar a chave SSH."}
    public = Path(str(key) + '.pub')
    if not public.is_file():
        raise ValueError("Chave pública ausente; chave privada existente preservada.")
    with tempfile.TemporaryDirectory(prefix='mcp-vps-askpass-') as temp:
        secret = Path(temp) / 'secret'
        secret.write_text(password, encoding='utf-8')
        secret.chmod(0o600)
        helper = Path(temp) / 'askpass'
        helper.write_text('#!/bin/sh\ncat -- "$MCP_VPS_SECRET_FILE"\n', encoding='utf-8')
        helper.chmod(0o700)
        env = os.environ.copy()
        env.update({'SSH_ASKPASS': str(helper), 'SSH_ASKPASS_REQUIRE': 'force',
                    'DISPLAY': 'mcp-vps', 'MCP_VPS_SECRET_FILE': str(secret)})
        args = ['ssh-copy-id', '-i', str(public), '-p', str(port), '-o', 'StrictHostKeyChecking=yes',
                '-o', 'PreferredAuthentications=password,keyboard-interactive', '-o', 'NumberOfPasswordPrompts=1',
                '--', f"{server['user']}@{host}"]
        copied = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=90, start_new_session=True)
    if copied.returncode:
        return {"ok": False, "error": (copied.stderr or 'Falha ao instalar chave.').replace(password, '[oculto]')[-4000:]}
    args = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'ConnectTimeout=10', '-i', str(key), '-p', str(port), '--', f"{server['user']}@{host}", 'true']
    verified = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if verified.returncode:
        return {"ok": False, "error": "Chave enviada, mas autenticação não foi validada: " + verified.stderr[-2000:]}
    registry = CONFIG_PATH.with_name(CONFIG_PATH.name + '.keys.json')
    with registry.with_name(registry.name + '.lock').open('a') as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        keys = json.loads(registry.read_text(encoding='utf-8')) if registry.exists() else {}
        keys[servidor] = str(key.resolve())
        fd, tmp = tempfile.mkstemp(prefix='.mcp-vps-keys-', dir=registry.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(keys, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, registry)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
    return {"ok": True, "servidor": servidor, "chave_publica": str(public)}


@mcp.tool()
def estado_servidor(servidor: str) -> dict:
    """Consulta kernel, uso de disco, memória e tempo ligado."""
    return _invoke(servidor, {"op": "status"}, 60)


@mcp.tool()
def estado_rede(servidor: str) -> dict:
    """Lista portas TCP/UDP, endereços e rotas existentes na VPS."""
    return _invoke(servidor, {"op": "network"}, 60)


@mcp.tool()
def ler_arquivo(servidor: str, caminho: str) -> dict:
    """Lê arquivo UTF-8 remoto dentro das raízes e retorna SHA-256."""
    return _invoke(servidor, {"op": "read", "path": caminho, "roots": _server(servidor).get("file_roots", [])}, 60)


@mcp.tool()
def gravar_arquivo(servidor: str, caminho: str, conteudo: str, sha256_atual: str = "") -> dict:
    """Grava arquivo UTF-8 atomicamente. Ao substituir, informe o SHA-256 retornado pela leitura."""
    return _invoke(servidor, {"op": "write", "path": caminho, "content": conteudo,
                             "expected_sha256": sha256_atual, "roots": _server(servidor).get("file_roots", [])}, 60)


@mcp.tool()
def instalar_pacotes(servidor: str, pacotes: list[str]) -> dict:
    """Instala pacotes cadastrados para o servidor usando apt ou dnf."""
    server = _server(servidor)
    allowed = _choices(server, "packages")
    if not pacotes or any(p not in allowed for p in pacotes):
        raise ValueError("Todos os pacotes precisam constar na lista packages do servidor.")
    manager = server.get("package_manager")
    if manager not in ("apt", "dnf"):
        raise ValueError("package_manager deve ser apt ou dnf.")
    return _invoke(servidor, {"op": "packages", "manager": manager, "packages": pacotes})


@mcp.tool()
def servico(servidor: str, nome: str, acao: str = "status") -> dict:
    """Consulta ou controla um serviço cadastrado. Ações: status, start, stop, restart, enable, disable."""
    server = _server(servidor)
    if nome not in _choices(server, "services"):
        raise ValueError("Serviço fora da lista services.")
    if acao not in ("status", "start", "stop", "restart", "enable", "disable"):
        raise ValueError("Ação de serviço inválida.")
    return _invoke(servidor, {"op": "service", "service": nome, "action": acao}, 200)


@mcp.tool()
def compose(servidor: str, projeto: str, acao: str = "status") -> dict:
    """Consulta ou sobe um projeto Docker Compose cadastrado; ação status ou up."""
    server = _server(servidor)
    projects = server.get("projects", {})
    if not isinstance(projects, dict) or projeto not in projects or not NAME.fullmatch(projeto):
        raise ValueError("Projeto não cadastrado.")
    if acao not in ("status", "up"):
        raise ValueError("Ação deve ser status ou up.")
    path = projects[projeto]
    if not isinstance(path, str) or not path.startswith("/") or ".." in Path(path).parts:
        raise ValueError("Caminho do projeto inválido.")
    return _invoke(servidor, {"op": "compose", "path": path, "action": acao,
                             "sudo": bool(server.get("docker_sudo", False))})


@mcp.tool()
def git(servidor: str, repositorio: str, acao: str = "status", branch: str = "") -> dict:
    """Clona, consulta, busca ou publica branch de repositório Git previamente cadastrado."""
    repositories = _server(servidor).get("git_repositories", {})
    if not isinstance(repositories, dict) or not NAME.fullmatch(repositorio) or repositorio not in repositories:
        raise ValueError("Repositório Git não cadastrado.")
    entry = repositories[repositorio]
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not isinstance(entry.get("url"), str):
        raise ValueError("Configuração Git inválida.")
    if acao not in ("clone", "status", "buscar", "publicar"):
        raise ValueError("Ação Git inválida.")
    return _invoke(servidor, {"op": "git", "action": acao, "path": entry["path"],
                             "url": entry["url"], "branch": branch})


@mcp.tool()
def caddy(servidor: str, acao: str, dominio: str = "", destino: str = "") -> dict:
    """Administra Caddy por VPS. Ações: instalar, adicionar, remover, listar, validar, verificar.

    Destino usa host:porta acessível a partir da VPS. Configure DNS e portas 80/443 para HTTPS.
    """
    if acao not in ("instalar", "adicionar", "remover", "listar", "validar", "verificar"):
        raise ValueError("Ação Caddy inválida.")
    dominio = dominio.lower().rstrip(".")
    if dominio and not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", dominio):
        raise ValueError("Domínio inválido.")
    if acao in ("adicionar", "remover", "verificar") and not dominio:
        raise ValueError("Informe um domínio válido.")
    if acao == "adicionar":
        match = re.fullmatch(r"([a-zA-Z0-9][a-zA-Z0-9.-]*):(\d{1,5})", destino)
        if not match or not 1 <= int(match.group(2)) <= 65535:
            raise ValueError("Destino deve ser host:porta.")
    return _invoke(servidor, {"op": "caddy", "action": acao, "domain": dominio, "upstream": destino})


@mcp.tool()
def verificar_conexao(servidor: str, destino: str, porta: int, rede_privada: bool = False) -> dict:
    """Verifica conectividade TCP entre VPS cadastradas, usando o IP privado configurado quando solicitado."""
    _server(servidor)
    peer = _server(destino)
    if not 1 <= porta <= 65535:
        raise ValueError("Porta inválida.")
    address = peer.get("private_host") if rede_privada else peer["host"]
    if not isinstance(address, str) or not address or any(c.isspace() for c in address):
        raise ValueError("Endereço solicitado não configurado para o destino.")
    return _invoke(servidor, {"op": "peer", "address": address, "port": porta}, 30)


def _close_tunnel(porta: int) -> bool:
    tunnel = TUNNELS.pop(porta, None)
    if tunnel is None:
        return False
    process, errors = tunnel
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    errors.close()
    return True


def _cleanup_tunnels() -> None:
    for porta in list(TUNNELS):
        _close_tunnel(porta)


atexit.register(_cleanup_tunnels)


@mcp.tool()
def abrir_tunel(gateway: str, destino: str, porta_destino: int, porta_local: int,
                 rede_privada: bool = False) -> dict:
    """Abre túnel TCP temporário apenas em 127.0.0.1 através de uma VPS cadastrada."""
    gateway_server, command = _ssh_base(gateway)
    peer = _server(destino)
    if not 1024 <= porta_local <= 65535 or not 1 <= porta_destino <= 65535:
        raise ValueError("Porta local deve estar entre 1024 e 65535; porta de destino entre 1 e 65535.")
    if porta_local in TUNNELS:
        if TUNNELS[porta_local][0].poll() is None:
            raise ValueError("Já existe túnel nesta porta local.")
        _close_tunnel(porta_local)
    address = peer.get("private_host") if rede_privada else peer["host"]
    if not isinstance(address, str) or not address:
        raise ValueError("Endereço de destino não configurado.")
    try:
        parsed = ipaddress.ip_address(address)
        endpoint = f"[{address}]" if parsed.version == 6 else address
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", address):
            raise ValueError("Endereço de destino inválido.")
        endpoint = address
    errors = tempfile.TemporaryFile(mode="w+t")
    command += ["-N", "-o", "ExitOnForwardFailure=yes", "-L",
                f"127.0.0.1:{porta_local}:{endpoint}:{porta_destino}", "--",
                f'{gateway_server["user"]}@{gateway_server["host"]}']
    process = None
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors)
        time.sleep(1)
        if process.poll() is not None:
            errors.seek(0)
            detail = errors.read()[-4000:]
            errors.close()
            return {"ok": False, "error": detail or "SSH encerrou antes de abrir o túnel."}
        TUNNELS[porta_local] = (process, errors)
    except BaseException:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        errors.close()
        raise
    return {"ok": True, "endereco_local": "127.0.0.1", "porta_local": porta_local,
            "gateway": gateway, "destino": destino, "porta_destino": porta_destino}


@mcp.tool()
def fechar_tunel(porta_local: int) -> dict:
    """Encerra um túnel temporário criado por este processo MCP."""
    return {"ok": _close_tunnel(porta_local), "porta_local": porta_local}


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
