# NVIDIA NIM Setup Guide

1. Obtain an NVIDIA NIM API key from NVIDIA NGC / build.nvidia.com.
2. Configure via environment variables in `.env` (never commit real keys):
   ```env
   NVIDIA_NIM_API_KEY=nvapi-...
   NVIDIA_NIM_BASE_URL=https://integrate.api.nvidia.com/v1
   NVIDIA_NIM_MODEL=meta/llama-3.1-8b-instruct
   ```
   Or configure directly in the Desktop Control Center (**AI Providers → NVIDIA NIM Configuration**), which encrypts the key using Windows DPAPI (`CryptProtectData`).
3. Verify connectivity in the UI (**Test**) or via `GET /ai/providers`.
