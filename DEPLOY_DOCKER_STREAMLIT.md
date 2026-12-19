# Docker Hub & Streamlit Community Cloud Deploy Runbook

> **Security First:** Never bake `.env`, `APIFY_TOKEN`, `EXA_API_KEY`, or `.streamlit/secrets.toml` into the Docker image or commit them to GitHub. Core execution stays **100% free (\$0)** with zero mandatory keys.

---

## 1. Author & Live Projects

- **Portfolio:** https://xestal-nitish-portfolio.streamlit.app
- **GitHub:** https://github.com/XestalNitish
- **LinkedIn:** https://www.linkedin.com/in/nitish-kumar-ai
- **Instagram:** https://www.instagram.com/x_estal_nitish

| Project | Live App |
| --- | --- |
| Ultimate Coding Agent | https://ultimate-coding-agent-by-x-estal-nitish.streamlit.app |
| X-Estal Enterprise Hybrid RAG Engine | https://xestal-enterprise-rag-engine-by-x-estal-nitish.streamlit.app |
| Invoice & Document Processing Agent | https://invoice-processing-agent-by-x-estal-nitish.streamlit.app |
| X-Estal Research Agent | https://xestal-research-agent-by-x-estal-nitish.streamlit.app |
| Code Dev Agent | https://code-dev-agent-by-x-estal-nitish.streamlit.app |
| Brain Tumor Classifier | https://brain-tumor-classifier-by-x-estal-nitish.streamlit.app |
| Bitcoin Close Price Predictor | https://x-estal-nitish-bit-coin-price-predictor.streamlit.app |

---

## 2. Pre-Flight Repo Hygiene & Secret Check (Windows PowerShell)

```powershell
cd D:\xestal-global-alpha
git status --short --branch
git check-ignore -v .env .streamlit/secrets.toml hub .agent_harnesses.json data/cache/x data/runs/x reports/runs/x
uv run pytest
```

Confirm `.env` and `.streamlit/secrets.toml` do **NOT** appear in `git status` or `git ls-files`.

---

## 3. Build & Verify Docker Image Locally (Lean CPU-First)

> **Prerequisite:** Start **Docker Desktop** on Windows first (`docker info` should print a server version).

```powershell
# Default lean CPU image (~600-800 MB, fast Streamlit boot, no PyTorch/CUDA bloat)
docker build -t xestalnitish/xestal-global-alpha:latest .

# Optional: validate docker-compose.yml syntax
docker compose config

# Local smoke test mounting persisted ./data and ./reports (no secrets baked in!)
docker run --rm -p 8501:8501 `
  --env-file .env `
  -v "${PWD}\data:/app/data" `
  -v "${PWD}\reports:/app/reports" `
  xestalnitish/xestal-global-alpha:latest
```

Open `http://127.0.0.1:8501` and verify health at `http://127.0.0.1:8501/_stcore/health` (returns `ok`).

*(Optional full NLP image with CPU-only PyTorch + Hugging Face transformers — larger ~1.8–2.4 GB):*
```powershell
docker build --build-arg INSTALL_TORCH=true -t xestalnitish/xestal-global-alpha:ml .
```

*(Or via Docker Compose):*
```powershell
docker compose up --build
```

---

## 4. Tag & Push to Docker Hub (`xestalnitish/xestal-global-alpha`)

*(Run manually once you're ready to publish — do not share your Docker Hub token in chat.)*

```powershell
docker login
docker tag xestalnitish/xestal-global-alpha:latest xestalnitish/xestal-global-alpha:v0.1.0
docker push xestalnitish/xestal-global-alpha:latest
docker push xestalnitish/xestal-global-alpha:v0.1.0
```

Verify the image appears at `https://hub.docker.com/r/xestalnitish/xestal-global-alpha`.

---

## 5. Deploy on Streamlit Community Cloud

1. Push your latest `main` branch to GitHub (`https://github.com/XestalNitish/xestal-global-alpha`).
2. Go to https://share.streamlit.io → **Create app → Yup, I have an app**.
3. Configure:
   - **Repository:** `XestalNitish/xestal-global-alpha`
   - **Branch:** `main`
   - **Main file path:** `app.py`
4. *(Optional)* Click **Advanced settings → Secrets** and paste only the keys you want (never commit `.streamlit/secrets.toml`!):
   ```toml
   APIFY_TOKEN = "your-apify-token"
   APIFY_ACTOR_ID = "x_estal/xestal-global-alpha-collector"
   APIFY_PROXY_GROUP = "NONE"
   EXA_API_KEY = ""
   SEC_USER_AGENT = "XestalGlobalAlpha/0.1 (your-email@example.com)"
   ```
5. Click **Deploy!**

### Free-Tier RAM & Cold-Start Notes
- Streamlit Community Cloud free tier allocates **~1 GB RAM** and sleeps idle apps after inactivity.
- `requirements.txt` intentionally omits `torch`/`transformers` so boot succeeds rapidly without OOM. `app.py` detects the lean runtime automatically and uses `--skip-sentiment` / cached replay cleanly.
- Because `data/runs/*` is gitignored, a fresh Streamlit Cloud container starts with no saved runs until a user clicks **Run Analysis** in the sidebar (which executes fast free price + news + purged walk-forward CV in seconds).
