# SachivaVoice

Telugu and English Voice AI phone helper for Andhra Pradesh Village & Ward Secretariats (Sachivalayams), built with built-in **Privacy Shield**.

## Run locally in VS Code (3 steps)

1. Open this folder in **VS Code**, open the **Terminal** (`Ctrl + ``), and run:
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # Mac/Linux:
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and paste your Sarvam AI key:
   ```
   SARVAM_API_KEY=your_real_key_here
   ```
   *(Never commit `.env` to GitHub — `.gitignore` already protects it.)*
3. Start the server:
   ```bash
   uvicorn app:app --reload --host 127.0.0.1 --port 8000
   ```
   Open **http://localhost:8000** in Chrome.

## Push safely to GitHub (for Phase 2 submission)

```bash
git init
git add .
git status   # verify .env is NOT listed!
git commit -m "Initial commit: SachivaVoice prototype with Privacy Shield"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

## Notes
- Sample Visakhapatnam / Pendurthi records are auto-seeded into `app.db` on first startup.
- Raw voice audio is processed strictly in memory and discarded immediately after transcription (Privacy Shield).
- Phone numbers are masked outside the authorized Oversight desk, and 12-digit Aadhaar-like numbers / OTPs are blocked automatically.
- Includes **Quick Demo Scenarios** buttons so you can demo cleanly even if auditorium Wi-Fi or the mic is noisy.
