# TOKENFUSE – Windows 11 Local AI Setup Guide (Ollama, 16 GB RAM)

This guide explains how to run **TOKENFUSE** locally on **Windows 11 (16 GB RAM)** with **Ollama** (`llama3.2`) at **$0 external API cost** *(local electricity and hardware costs still apply)*.

---

## 1. Install Ollama & Pull `llama3.2`

1. Download and install **Ollama for Windows** from [https://ollama.com/download/windows](https://ollama.com/download/windows).
2. Open **Windows PowerShell** and verify installation:
   ```powershell
   ollama --version
   ```
3. Pull the recommended 16 GB RAM starter model (`llama3.2`, ~2 GB):
   ```powershell
   ollama pull llama3.2
   ```
4. Verify installed models:
   ```powershell
   ollama list
   ```

---

## 2. Start and Stop Ollama

* **Start**: Ollama runs as a Windows tray/background service automatically after installation, or you can start it manually in PowerShell:
  ```powershell
  ollama serve
  ```
* **Verify local API**:
  ```powershell
  Invoke-RestMethod http://127.0.0.1:11434/api/tags
  ```
* **Stop**: Right-click the Ollama icon in the Windows system tray and choose **Quit Ollama** (or stop the `ollama serve` terminal with `Ctrl+C`).

---

## 3. Configure TOKENFUSE Backend Locally

Create or update `backend/.env` (never commit `.env` to Git):

```env
ENVIRONMENT=development
AUTH_MODE=local
AUTH_SECRET=replace-with-a-random-string-at-least-32-chars
DB_PATH=data/usage.db

# Local Ollama configuration (16 GB RAM defaults)
OLLAMA_BASE_URL=http://127.0.0.1:11434/v1
OLLAMA_MODEL=llama3.2
OLLAMA_TIMEOUT_SECONDS=60
OLLAMA_NUM_CTX=4096
OLLAMA_KEEP_ALIVE=5m
OLLAMA_MAX_CONCURRENT_REQUESTS=1
```

Start the FastAPI backend:

```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

---

## 4. Configure TOKENFUSE Frontend Locally

In a second PowerShell terminal:

```powershell
cd frontend
$env:VITE_API_BASE_URL="http://127.0.0.1:8000"
$env:VITE_USE_MOCK_DATA="false"
npm run dev
```

Open `http://127.0.0.1:5173`.

---

## 5. Test the Local Provider

1. Navigate to `/chat` → select **Ollama (Local)** and **`ollama-local`** (`llama3.2`).
2. Send a prompt and confirm the response metadata displays `provider: ollama`, `$0.000000`, and `actual` (or `est.` if Ollama omits usage fields).
3. Navigate to `/agent` → select **`ollama-local`**, enter a task, and click **Run agent**.

---

## 6. Switching Models Without Code Changes

Pull another model (for example `qwen2.5-coder:3b` or `mistral`) and update `OLLAMA_MODEL` in `backend/.env`, then restart the backend:

```powershell
ollama pull qwen2.5-coder:3b
```
```env
OLLAMA_MODEL=qwen2.5-coder:3b
```

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Ollama server is unavailable` (`502`) | Ollama is not running or `OLLAMA_BASE_URL` is wrong | Start `ollama serve` and confirm `http://127.0.0.1:11434/api/tags` responds |
| `Ollama model '...' was not found` (`502`) | Model not downloaded yet | Run `ollama pull llama3.2` |
| `Ollama request timed out` (`504`) | Cold model load or heavy prompt | Increase `OLLAMA_TIMEOUT_SECONDS=90` |
| `Insufficient memory` (`502`) | 16 GB RAM exhausted by other apps or large model | Close heavy apps, keep `OLLAMA_MAX_CONCURRENT_REQUESTS=1`, or lower `OLLAMA_NUM_CTX=2048` |

---

## 8. Security Limitations & Public Deployment Distinction

* **Never expose port `11434` or `127.0.0.1` to the public internet** (no ngrok/tunneling to your laptop).
* **Public GitHub Pages + Render (`https://tokenfuse-zign.onrender.com`)**: Render runs in the cloud and **cannot** reach `127.0.0.1` on your laptop. On Render, `OLLAMA_BASE_URL` remains unset so `ollama-local` cleanly reports unavailable and `mock-v1` remains available for public demo/testing.
