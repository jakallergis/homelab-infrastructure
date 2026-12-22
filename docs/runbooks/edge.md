# Runbook: edge pair

`edge01` (`.33`, on `pve01`) and `edge02` (`.34`, on `pve02`) will hold the floating IP `.30` and
end TLS for `*.lab.krikri.dev`. Live runs need approval (see `AGENTS.md`). Change one node at a
time and check it before the other. Run all commands from the repo root.

```sh
export PATH=$HOME/.cache/homelab-infrastructure/venv/bin:$PATH
```

## Current state

- Step 8a (packages and certificate): coded, not applied.
- Not built yet: the HAProxy and Keepalived configurations (8b), the checks in `verify.yml` (8c),
  VRRP (8d).

## How it is built

| Item | Where |
|---|---|
| Packages | `haproxy`, `keepalived`, `certbot`, `python3-certbot-dns-cloudflare` from Debian 13, not pinned (`roles/edge_install`) |
| Keepalived | Masked (`/etc/systemd/system/keepalived.service` → `/dev/null`) until step 8d |
| Certificate | Each node gets its own, for `*.lab.krikri.dev`, name `lab.krikri.dev` (`roles/edge_tls`, `inventory/group_vars/edge.yml`) |
| Staging or production | `edge_acme_staging` in `inventory/group_vars/edge.yml`. Default `true` (staging) |
| Let's Encrypt account | Made by Certbot, without an email address |
| Cloudflare token on the node | `/etc/letsencrypt/cloudflare.ini`, root, mode `0600` |
| HAProxy PEM file | `/etc/haproxy/certs/lab.krikri.dev.pem` (chain and key), root, mode `0600`. Written by the deploy hook `/usr/local/sbin/edge-haproxy-pem` |
| Renewal | Debian's `certbot.timer`. After each renewal, the hook writes the PEM file again and reloads HAProxy if `haproxy -c` passes |

## Cloudflare tokens

One token for each edge node, so that one node's token can be revoked alone. In the Cloudflare
dashboard: My Profile → API Tokens → Create Token → Custom token.

- Name: `homelab-certbot-edge01` (then `homelab-certbot-edge02`)
- Permissions: Zone → DNS → Edit
- Zone Resources: Include → Specific zone → `krikri.dev`
- No other permission. Cloudflare shows the value once. Put it straight into Vault (below).

`secrets/edge.yml` (Vault) holds both values. Create it (it opens an editor):

```sh
ansible-vault create --vault-password-file "$HOMELAB_PRIVATE_DIR/vault-pass" secrets/edge.yml
```

with this content, the real values in place of the words:

```yaml
cloudflare_api_tokens:
  edge01: <token of homelab-certbot-edge01>
  edge02: <token of homelab-certbot-edge02>
```

To replace a token: create the new one, `ansible-vault edit` the file, apply to that node, then
delete the old token in Cloudflare.

## Apply

One node at a time. Do `edge02` only after `edge01` passes the checks.

```sh
ansible-playbook playbooks/site.yml --limit edge01 --check --diff --ask-pass --ask-become-pass --vault-password-file "$HOMELAB_PRIVATE_DIR/vault-pass"
ansible-playbook playbooks/site.yml --limit edge01 --diff --ask-pass --ask-become-pass --vault-password-file "$HOMELAB_PRIVATE_DIR/vault-pass"
```

On the first install, skip the `--check` line: check mode does not install the packages, so the
tasks after them fail.

## Check a node

Read-only. On `edge01` (use `.34` for `edge02`):

```sh
ssh -t john@192.168.0.33 'sudo certbot certificates'
ssh -t john@192.168.0.33 'systemctl is-enabled keepalived; systemctl is-active haproxy; systemctl list-timers certbot.timer --no-pager'
ssh -t john@192.168.0.33 'sudo stat -c "%a %U %n" /etc/letsencrypt/cloudflare.ini /etc/haproxy/certs/lab.krikri.dev.pem'
```

Expect: the certificate for `*.lab.krikri.dev` (a staging certificate shows `INVALID: TEST_CERT`),
`masked`, `active`, a next run for `certbot.timer`, and `600 root` for both files.

Test the renewal. This uses the staging server and does not count against the limits:

```sh
ssh -t john@192.168.0.33 'sudo certbot renew --dry-run'
```

## Switch to production

Only after both nodes have a working staging certificate. Set `edge_acme_staging: false`, then apply
to `edge01`, check it, then `edge02`. The role sees that the certificate came from staging and asks
for a new one. Production allows 5 certificates a week for the same names, and each node counts.

## Undo

On a node: `sudo certbot delete --cert-name lab.krikri.dev`, then `sudo apt purge haproxy keepalived
certbot python3-certbot-dns-cloudflare` and remove `/etc/letsencrypt` and `/etc/haproxy/certs`.
Delete the node's token in Cloudflare.
