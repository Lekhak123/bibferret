# Run bibferret on a server

```bash
bibferret web --url https://bib.example.edu --update-every 7 --login --group lab
```

| Option | Variable | Meaning |
|---|---|---|
| `--url` | `BIBFERRET_URL` | public address, also with a path like `https://example.edu/bib` |
| `--update-every` | `BIBFERRET_UPDATE_DAYS` | look for a new dump at the start and then every so many days |
| `--login` | `BIBFERRET_LOGIN=1` | ask for the user name and password of an account of this server |
| `--group` | `BIBFERRET_GROUP` | only members of this group |
| | `BIBFERRET_PAM_SERVICE` | PAM service, default `login` |

This folder has a systemd unit with gunicorn and an nginx site. On Ubuntu:

```bash
sudo useradd --system --home /var/lib/bibferret bibferret
sudo python3 -m venv /opt/bibferret
sudo /opt/bibferret/bin/pip install "bibferret[server] @ git+https://github.com/Lekhak123/bibferret"
sudo cp deploy/bibferret.service /etc/systemd/system/     # change the address and the group first
sudo systemctl enable --now bibferret
```

- **One worker.** Streamlit keeps open pages in the memory of its process, so use `-w 1`. Its threads serve several people at once.
- **The first start** builds the index in the background. The page works a few minutes later.
- **The proxy** has to run on the same machine, pass websockets on, and set `X-Forwarded-Proto` and `X-Forwarded-For` as in `nginx.conf`.

## Login

The login uses PAM, so it accepts the accounts of the server, including LDAP or Active Directory through SSSD.

- It works only over HTTPS. Passwords are checked by PAM and are never stored or logged.
- To check local accounts, the service has to be in the group `shadow`, which can read all password hashes of the server. The unit runs it as a user of its own without other rights. If this is too much for your server, leave the login out and protect the page in the proxy, for example with single sign-on or a VPN.
- After 10 wrong tries from one address, or 20 for one user, the login is blocked for 15 minutes. `root` can never log in.
- A session lasts 12 hours. Delete `session.key` next to the index and restart to end all sessions.
