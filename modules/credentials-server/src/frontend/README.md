# Summary

A frontend for interacting with the credentials server.

## How to use

When you deploy in cyberlab, the wireguard setup will spin up the credentials server backend as well.
It will create an API key, and zip up the frontend and put it on the local jumpbox.

run:

```sh
rsync -a -e 'ssh -i <path_to_key>' <path_on_local> <username>@<ip>:/home/ubuntu/frontend.tar.gz
```

You should now have the frontend along with the API key in the `.env` file.

# Alternate VPN config provisioner

This folder also contains a Go web server (`credsrv.go`) that allows users to request a VPN config, provided they submit their name and the access secret. The web server will then assign a unique config to a user, from its folder of VPN configs. This assumes the configs have been pre-generated. VPN configs are opened by the web server at startup, so adding more configs to the folder later has no effect.

  - Prerequisites: `sudo apt install golang` (should be pre-installed via the module manifest)
  - Build: `go build -o credsrv credsrv.go`
  - Run: `./credsrv <confs_dir>`

## Getting the configs

You will need to get the configs folder ready before starting the web server. Assuming the backend has generated them, they should be available on the Ansible machine as `user_configs.zip`.

## Running locally

If you intend to run `credsrv` on a local machine, transferring the user configs zip is a hassle. To make things easier:

  1. Ensure you have `unzip` installed (`sudo apt install unzip` if not).
  2. Copy `download.go` onto the Ansible machine.
  3. Run `go build -o download download.go` to compile it.
  4. Run `./download user_configs.zip` to run a web server (on port 8070, for downloading the zip file).
  5. Forward the port to your local machine (`ssh -i cyberlab-jumpbox-ssh-key.pem -L 8070:<ansible_ip>:8070 -Nf <user>@<public_ip>`).
  6. On your local machine, run `curl -Lo user_configs.zip http://localhost:8070/download` (or, alternatively, go to http://localhost:8070 and click download).
  7. Run `unzip user_configs.zip`
  8. Run `./credsrv tmp/credentials-server/src/wireguard-users/` (yes, the .conf files are a long way down)

## Logs

Logs are written to standard output and also to a file named `<timestamp>.txt`. Timestamp is when the program was started and is in local time.

Beware a cluttered folder.
