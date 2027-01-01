# Local Ollama Setup Guide

1. Install Ollama for Windows and ensure it is listening on `http://localhost:11434`.
2. Pull CPU-friendly models suitable for 16 GB RAM Windows 11 hosts:
   ```powershell
   ollama pull qwen3:0.6b
   ollama pull nomic-embed-text
   ```
3. Or pull models from the Desktop Control Center (**AI Providers → Local Ollama Models**).
4. Enable **Local-Only Privacy Mode** in **AI Providers** to guarantee no prompts are routed externally.
