# Runbook: Swarm stacks

The stack files in `stacks/` define Traefik, Portainer and adguardhome-sync. `playbooks/stacks.yml`
is the only way they reach the Swarm. Portainer shows these stacks as "limited" and does not own
them: change them in Git, never in its UI. Live runs need approval (see `AGENTS.md`). Run all
commands from the repo root.

```sh
export PATH=$HOME/.cache/homelab-infrastructure/venv/bin:$PATH
```

## Current state

- All three stacks are deployed. On 2026-11-13, `verify.yml` passed and `docker service ls` showed
  every service with all its replicas.
- The Portainer login works (2026-11-15). The sync to `dns02` works (2026-11-25).
- The Portainer environment `primary` was added in the UI on 2026-12-19 (see below). The `-H` flag
  never created it, and the cause is UNKNOWN. The flag is removed from the stack file.
- `docker01` lost its network several times (2026-11-18, -20, -25, and later). Its tasks started
  again, and one Traefik replica moved to another node. `pve01` has a Realtek RTL8168 NIC (driver
  `r8169`), which is the suspected cause (UNKNOWN until confirmed).

## The stacks

| Stack | Runs | Reached at |
|---|---|---|
| `traefik` | 2 replicas, at most 1 per node, managers only | Port `18080` in host mode, only on the 2 nodes that run it. `/ping` answers 200 |
| `portainer` | Server on `docker01` (data in volume `portainer_data`), agent on every node | `portainer.lab.krikri.dev` and `portainer.localhost` through Traefik |
| `adguardhome-sync` | 1 replica | Nothing. It copies `dns01` → `dns02` every 10 minutes |

Versions are the image tags in each file. `make test` checks each file with `docker stack config`
(Docker's own parser, version 29.9.3), checks that each image has a version tag, and checks that
Traefik trusts only the edge IPs from the inventory.

Not tested offline: Traefik's command-line flags. They come from the Traefik documentation. The
first deploy and `verify.yml` test them.

## Passwords

`secrets/stacks.yml` (Vault) holds `portainer_admin_password` and `adguard_admin_password`. The
playbook creates a Swarm secret with the same name from each one, only if it does not exist.

- `adguard_admin_password` must be the password whose hash is in `secrets/dns.yml`. AdGuard Home
  blocks a client for 15 minutes after 5 failed logins, so a wrong value blocks the sync.
- Portainer reads its password only at the first start. After that, the UI owns it.

## The Portainer environment

Portainer reaches the Swarm through the agents. The environment is kept in the volume
`portainer_data`, so add it again only if that volume is new or lost:

1. Restart the agents first if they started more than 72 hours ago. An agent turns off its API when
   no Portainer connects to it within 72 hours (the log says `no client was associated after the
   timeout`). This is a live action that needs approval:
   `ssh -t john@192.168.0.21 'sudo docker service update --force portainer_agent'`
2. In Portainer: Environments → Add environment → Docker Swarm → Agent. Name `primary`, address
   `tasks.agent:9001`. Do not run the agent deploy command that the page shows: the stack already
   runs the agents.

Create the file (it opens an editor; write the two lines `name: value`):

```sh
ansible-vault create --vault-password-file "$HOMELAB_PRIVATE_DIR/vault-pass" secrets/stacks.yml
```

### Change a password

A Swarm secret cannot change, and Swarm does not delete a secret that a service uses.

1. Change the value with `ansible-vault edit`.
2. For the AdGuard password: `sudo docker stack rm adguardhome-sync`, then
   `sudo docker secret rm adguard_admin_password` on a manager.
3. Run the deploy. It creates the secret again and deploys the missing stack.

## Deploy

```sh
ansible-playbook playbooks/stacks.yml --check --diff --ask-pass --ask-become-pass --vault-password-file "$HOMELAB_PRIVATE_DIR/vault-pass"
ansible-playbook playbooks/stacks.yml --diff --ask-pass --ask-become-pass --vault-password-file "$HOMELAB_PRIVATE_DIR/vault-pass"
ansible-playbook playbooks/verify.yml --limit swarm_managers --ask-pass --ask-become-pass
```

A stack is deployed only if its file changed or the stack does not exist. After a failed deploy,
add `-e stacks_force=true`: the file on the host is already new, so the next run would skip it.

## Open Portainer before the edge exists

`.dev` is on the browsers' HSTS preload list: a browser uses only HTTPS for every `*.krikri.dev`
name, on every port, and does not let you skip the certificate warning. Traefik's port `18080` is
plain HTTP, so no browser can open `portainer.lab.krikri.dev` until the edge serves HTTPS
(milestone 8). Tools that are not browsers (`curl`, Ansible) are not affected.

Until then, open Portainer through an SSH tunnel to Traefik. Traefik also accepts the name
`portainer.localhost`. Browsers send every `*.localhost` name to `127.0.0.1` without `/etc/hosts`,
and `.localhost` is not under HSTS. This changes nothing on the hosts.

1. Find a node that runs Traefik. It prints `200`. Try `.22` and `.23` if `.21` fails:
   `curl -s -o /dev/null -w '%{http_code}\n' http://192.168.0.21:18080/ping`
2. On the machine that runs the browser, start the tunnel to that node and keep it open:
   `ssh -N -L 18080:192.168.0.21:18080 john@192.168.0.21`
3. In Chrome or Firefox, open `http://portainer.localhost:18080` and log in as `admin`. Stop the
   tunnel with Ctrl+C.

If Traefik is down, tunnel to the container instead. Its address on `docker_gwbridge` (the bridge
that connects Swarm containers to their host) changes each time the container starts. It is the
`172.18.` address that this command prints:

```sh
ssh -t john@192.168.0.21 'sudo nsenter --net="$(sudo docker inspect --format "{{.NetworkSettings.SandboxKey}}" "$(sudo docker ps -q -f name=portainer_portainer)")" ip -4 -brief addr'
```

Then `ssh -N -L 9000:172.18.0.X:9000 john@192.168.0.21` and open `http://localhost:9000`.

Check the Traefik route from the terminal (use a node that answers `/ping`). The page title must be
Portainer:

```sh
curl -s --resolve portainer.lab.krikri.dev:18080:192.168.0.21 http://portainer.lab.krikri.dev:18080/ | grep -i '<title>'
```

## The Docker socket

Traefik and the Portainer agent mount `/var/run/docker.sock`. Anything that controls that socket
controls the node as root, and on a manager it controls the whole Swarm. `:ro` does not limit
this: it protects the file, not the API. A bug in Traefik that lets a request run code is the main
path. Traefik is reached only from the LAN and the tailnet, never from the internet. A socket
proxy that allows only read requests would limit Traefik. It is not used now.

## Check health

```sh
ansible-playbook playbooks/verify.yml --limit swarm_managers --ask-pass --ask-become-pass
ssh -t john@192.168.0.21 'sudo docker service ls'
```

## Remove the stacks

On a manager. This keeps the volume `portainer_data` and the secrets. `adguardhome-sync` only
copied `dns01`'s settings to `dns02`, so removing it undoes nothing on `dns02`.

```sh
ssh -t john@192.168.0.21 'sudo docker stack rm adguardhome-sync portainer traefik'
```
