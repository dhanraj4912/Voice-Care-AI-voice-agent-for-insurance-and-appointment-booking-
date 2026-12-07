# Deploying VoiceCare to an Azure VM with voicecare.shop

One Ubuntu VM runs everything:

```
Browser ──HTTPS──> Nginx ──┬──> /            React build in /var/www/voicecare
                           └──> /api/...     Uvicorn (FastAPI) on 127.0.0.1:8000 ──> PostgreSQL 16 on localhost
```

Replace these placeholders as you go:

| Placeholder | Meaning |
| --- | --- |
| `VM_IP` | the VM's public IP address |
| `KEY.pem` | the SSH key file Azure gave you |
| `YOUR_GITHUB_REPO_URL` | your repository's clone URL |
| `DB_PASSWORD` | a password you generate in step 5 |

You need: an Azure for Students subscription, the voicecare.shop domain on Hostinger, a Groq API key,
and Git plus Node 22 or newer on your laptop.

---

## 1. Put the cleaned code on GitHub

Replace the files in your local repository with this folder's contents (keep your `.git` folder), then:

```bash
git add -A
git commit -m "Clean up project, add real auth, PostgreSQL support and deployment files"
git push
```

The old `.gitignore` did not actually ignore `Backend/.env`. Check whether your Groq key was ever pushed:

```bash
git log --all --oneline -- Backend/.env
```

If that prints anything, create a new key at https://console.groq.com/keys and delete the old one.

## 2. Create the VM

Sign up at https://azure.microsoft.com/free/students with your college email, then open https://portal.azure.com.

First find the regions your subscription may use: search **Policy** → **Assignments** →
**Allowed resource deployment regions** → note the list. Creating anything outside that list fails
with `RequestDisallowedByAzure`.

Then **Virtual machines → Create → Azure virtual machine**:

| Field | Value |
| --- | --- |
| Resource group | new: `voicecare-rg` |
| Virtual machine name | `voicecare-vm` |
| Region | one from your allowed list (pick the one nearest India) |
| Availability options | No infrastructure redundancy required |
| Image | Ubuntu Server 24.04 LTS (x64) |
| Size | `Standard_B1s`; if it is unavailable, `B2ats v2` |
| Authentication type | SSH public key, username `azureuser`, generate new key pair |
| Public inbound ports | SSH (22), HTTP (80), HTTPS (443) |
| Management → Auto-shutdown | Off |

Click **Review + create → Create** and download the `.pem` key when asked. Never commit that file.
Open the VM's **Overview** page and copy its **Public IP address**.

Test the login from your laptop:

```bash
ssh -i KEY.pem azureuser@VM_IP
```

## 3. Point voicecare.shop at the VM (Hostinger)

In hPanel: **Domains → voicecare.shop → DNS / Nameservers → DNS records**.

1. Delete the existing `A`, `AAAA` and `CNAME` records for `@` and `www` (they point to Hostinger parking or your old EC2 server).
2. Add two records:

| Type | Name | Points to | TTL |
| --- | --- | --- | --- |
| A | `@` | `VM_IP` | 300 |
| A | `www` | `VM_IP` | 300 |

Check from your laptop until both return `VM_IP` (usually minutes, sometimes an hour or two):

```bash
nslookup voicecare.shop
nslookup www.voicecare.shop
```

## 4. Prepare the server

All remaining commands run on the VM unless a step says "on your laptop".

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-venv python3-pip git nginx postgresql certbot python3-certbot-nginx
```

A B1s VM has 1 GB of RAM. Add 1 GB of swap so installs do not run out of memory:

```bash
sudo fallocate -l 1G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 5. Create the database

Generate a password (letters and digits only, so it needs no escaping in the URL) and keep it for step 6:

```bash
openssl rand -hex 16
```

```bash
sudo -u postgres psql -c "CREATE USER voicecare WITH PASSWORD 'DB_PASSWORD';"
sudo -u postgres psql -c "CREATE DATABASE voicecare OWNER voicecare;"
```

## 6. Install and start the backend

```bash
cd ~
git clone YOUR_GITHUB_REPO_URL voicecare
cd voicecare/Backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

(If the repository is private, GitHub asks for your username and a personal access token as the password.)

Generate a secret key:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Create the settings file with `nano .env`:

```ini
ENV=production
DATABASE_URL=postgresql+asyncpg://voicecare:DB_PASSWORD@localhost:5432/voicecare
SECRET_KEY=paste-the-secret-key-here
ADMIN_EMAIL=admin@voicecare.com
ADMIN_PASSWORD=choose-an-admin-password
GROQ_API_KEY=gsk_your_key
GROQ_CHAT_MODEL=openai/gpt-oss-120b
GROQ_STT_MODEL=whisper-large-v3
CORS_ORIGINS=https://voicecare.shop,https://www.voicecare.shop
CLINIC_TIMEZONE=Asia/Kolkata
```

```bash
chmod 600 .env
python -m services.seed_data          # creates the tables and the demo doctors and patients
```

**About the admin password.** The login page shows the hint "Admin: admin@voicecare.com / admin123".
If you set `ADMIN_PASSWORD=admin123`, every visitor can log in as admin and read or delete all patient
data, including anything real people register. For a recruiter demo that may be what you want; if not,
choose another password here and remove that hint line from `src/pages/Login.jsx`.

Quick test, then stop it with Ctrl+C:

```bash
uvicorn main:app --host 127.0.0.1 --port 8000
# in a second SSH window:
curl http://127.0.0.1:8000/api/health        # {"status":"ok"}
```

Run it as a service so it starts on boot and restarts if it crashes:

```bash
sudo cp ~/voicecare/deploy/voicecare.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now voicecare
sudo systemctl status voicecare --no-pager    # should say "active (running)"
```

## 7. Build the frontend (on your laptop) and upload it

A 1 GB VM is too small to build comfortably, and the build is only static files anyway.
On your laptop, in the project root:

```bash
npm install
npm run build
scp -i KEY.pem -r dist azureuser@VM_IP:~/
```

No API address needs configuring: the app calls `/api` on its own domain.

Back on the VM:

```bash
sudo mkdir -p /var/www/voicecare
sudo rm -rf /var/www/voicecare/*
sudo cp -r ~/dist/* /var/www/voicecare/
```

## 8. Configure Nginx

```bash
sudo cp ~/voicecare/deploy/nginx-voicecare.conf /etc/nginx/sites-available/voicecare
sudo ln -s /etc/nginx/sites-available/voicecare /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

http://voicecare.shop should now show the login page (the microphone will not work until step 9).

## 9. Turn on HTTPS

Run this only after step 3's `nslookup` returns your VM's IP:

```bash
sudo certbot --nginx -d voicecare.shop -d www.voicecare.shop
```

Enter your email, accept the terms, and Certbot installs the certificate and redirects HTTP to HTTPS.
It renews automatically; confirm with:

```bash
sudo certbot renew --dry-run
```

Browsers only allow microphone access on HTTPS pages, so voice input depends on this step.

## 10. Check everything

1. Open https://voicecare.shop and log in as the admin. Dashboard, Patients, Appointments, Insurance and Requests should all load.
2. Log out, log in as `rahul@email.com` / `rahul123`, open **Voice AI Booking**, start a session and type "Do I have insurance?". The Insurance Agent card should finish with the policy result.
3. Hold the mic button, say "Book me a cardiologist on Monday at 10:30", release.

If the agent answers "I'm having trouble right now", look at the backend log:

```bash
sudo journalctl -u voicecare -n 50 --no-pager
```

## Updating the site later

Backend change:

```bash
cd ~/voicecare && git pull
cd Backend && source venv/bin/activate && pip install -r requirements.txt
sudo systemctl restart voicecare
```

Frontend change: repeat step 7.

## Day-to-day commands

| Task | Command |
| --- | --- |
| Live backend logs | `sudo journalctl -u voicecare -f` |
| Restart backend | `sudo systemctl restart voicecare` |
| Nginx error log | `sudo tail -n 50 /var/log/nginx/error.log` |
| Open the database | `sudo -u postgres psql voicecare` |
| Back up the database | `sudo -u postgres pg_dump voicecare > ~/voicecare-$(date +%F).sql` |
| Reset demo data | `sudo systemctl stop voicecare`, then `sudo -u postgres psql -c "DROP DATABASE voicecare;" -c "CREATE DATABASE voicecare OWNER voicecare;"`, then `sudo systemctl start voicecare` and run the seed command from step 6 |

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| `RequestDisallowedByAzure` when creating the VM | Region not in your allowed list (step 2) |
| Size `B1s` shows "NotAvailableForSubscription" | Pick `B2ats v2`, or try another allowed region |
| `Permissions for 'KEY.pem' are too open` (Linux/macOS) | `chmod 400 KEY.pem` |
| Browser shows 502 Bad Gateway | Backend is down: `sudo systemctl status voicecare`, then read the log |
| Log says "Production settings are incomplete" | A required line is missing from `Backend/.env` |
| Voice session will not start (503) | `GROQ_API_KEY` is missing or wrong in `.env` |
| Log shows a Groq "model" error | Groq retired or renamed the model: set `GROQ_CHAT_MODEL` to a current one from https://console.groq.com/docs/models and restart |
| Microphone does nothing | The page is not on HTTPS yet (step 9), or the browser's mic permission was denied |
| Certbot fails with a DNS or "unauthorized" error | DNS has not reached the VM yet; wait and re-run step 9 |

## Keeping it free and safe

- Check **Cost Management → Cost analysis** in the Azure portal once a month. The VM's free hours cover the
  B1s itself; the disk and public IP draw a little from your credit.
- Anyone who registers can use the agent, which spends your Groq quota. Setting
  `REQUIRE_ADMIN_APPROVAL=true` in `.env` makes new accounts wait for you on the Requests page.
- Voice conversations live in the API's memory, so keep it at one worker (the service file does) and
  expect open chats to reset when the backend restarts.
