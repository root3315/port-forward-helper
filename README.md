# port-forward-helper

Quick utility to manage SSH local port forwards. Because I keep forgetting which tunnels I have running and what ports they're on.

## Why

SSH port forwarding is great until you have 5 tunnels open and can't remember:
- Which local port maps to which remote server
- Whether that database tunnel is still alive
- How to restart it without typing the full ssh command again

This tool keeps track of your forwards and gives you simple commands to manage them.

## Installation

```bash
pip install -r requirements.txt
chmod +x port_forward_helper.py
```

Or just symlink it somewhere in your PATH:

```bash
ln -s $(pwd)/port_forward_helper.py ~/.local/bin/port-forward
```

## Usage

### Add a new forward

```bash
./port_forward_helper.py add mydb 5433 db.production.com 5432 -u admin
./port_forward_helper.py add redis 6380 10.0.0.5 6379 -o "-i ~/.ssh/id_ed25519"
```

This creates an SSH tunnel from your local port to the remote server. The config gets saved so you can restart it later.

### Set a custom connection timeout

If you're connecting to a slow or unreliable network, you can set a custom timeout:

```bash
./port_forward_helper.py add mydb 5433 db.production.com 5432 -t 60
```

The default timeout is 30 seconds. If the connection doesn't establish within this time, the forward fails and cleans up.

### List all forwards

```bash
./port_forward_helper.py list
```

Shows you everything you've configured and whether each tunnel is currently running.

### Stop a forward

```bash
./port_forward_helper.py stop mydb
```

Kills the SSH process and removes it from the active list (config stays).

### Restart a forward

```bash
./port_forward_helper.py restart mydb
```

Useful when your SSH connection dropped or you need to reconnect after waking from sleep.

### Remove a forward completely

```bash
./port_forward_helper.py remove mydb
```

Stops the tunnel and deletes the config.

## Config Location

Everything lives in `~/.port-forward-helper/`:
- `forwards.json` - Your configured forwards
- `pids/` - PID files for tracking running tunnels

## Notes

- Port availability is checked before starting a forward
- Uses `ss` or `lsof` to check if ports are in use
- Tunnels run in the background as separate process groups
- Connection timeout prevents stalled connections (default: 30s)
- No daemon, no systemd integration - just simple subprocess management

## License

Do whatever you want with it.
