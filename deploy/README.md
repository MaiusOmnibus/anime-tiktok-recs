# Clipper online

One container holds everything: dashboard, scheduler, transcription, clip finding, rendering and posting. Your phone is only the remote control.

## Modal (what the workflow uses)
Free plan: $30 of computing every month. An idle Clipper uses an estimated $9 of it, one hour of making clips about $0.12.

1. Create an account at modal.com, then a token under Settings, API Tokens.
2. In this repository: Settings, Secrets and variables, Actions. Add `MODAL_TOKEN_ID`, `MODAL_TOKEN_SECRET` and `CLIPPER_PASSWORD` (your own, 10 characters or more).
3. Actions, "Deploy Clipper", open the latest run, "Re-run all jobs". Later changes to the code deploy by themselves.

In Modal, also set a workspace budget of $30, so a mistake can never cost more than the free credit.
The first start also brings yt-dlp and its JavaScript engine; yt-dlp then updates itself in `/data/tools`. `deploy/check_cloud.py` uses a running server like a phone would, and the workflow "Test the cloud image" runs it against the real image.

Forgot the password? Change the `CLIPPER_PASSWORD` secret and run the workflow again. That signs out every device.

## Any other server
Normal disks need no `CLIPPER_DB`. Put HTTPS in front of it (Caddy does this by itself); never open port 8420 to the internet directly.

```bash
docker build -t clipper .
docker run -d --restart unless-stopped -p 127.0.0.1:8420:8420 -v clipper:/data -e CLIPPER_PASSWORD='…' clipper
```

## Environment
| Name | Meaning |
|---|---|
| `CLIPPER_PASSWORD` | Required online. Changing it resets the password |
| `CLIPPER_HOME` | Permanent storage, `/data` in the image |
| `CLIPPER_DB` | Local folder for the live database when `CLIPPER_HOME` is a network volume (see `persist.py`) |
| `CLIPPER_THREADS` | Cores to use |
| `CLIPPER_HOUR_COST`, `CLIPPER_MONTH_COST`, `CLIPPER_BUDGET` | Starting values for the cost estimate and limit; later changed under Settings |
