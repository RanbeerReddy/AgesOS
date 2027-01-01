# Security & Capability Model

## Defense in Depth
1. **Python `PolicyEngine` & `ApprovalManager`:** Default-deny per-agent tool authorization, single-use `X-Operator-Token` approvals, and `AuditLog` persistence before execution.
2. **Python `CapabilityManager` (`aegisos/security/capabilities.py`):** Issues short-lived, risk-classified (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`), argument-bound (`allowed_paths`), optionally `single_use` grants.
3. **C++ `CapabilityValidator` (`native/include/security/capability_validator.hpp`):** Independently validates `capability_grant` on every sensitive IPC operation (`grant_id`, required capability, `expires_at`, `revoked`, and `single_use` replay protection).
4. **Module-Level Guards:**
   - `PathValidator` blocks relative paths, `..` traversal, sibling prefix bypasses, and Windows reparse points/junctions/symlinks.
   - `ProcessService` blocks terminating protected system processes or self.
   - `CommandExecutionService` enforces an executable allowlist, argument-array quoting, and explicit approval for shells (`powershell.exe`, `pwsh.exe`, `cmd.exe`).
   - `SecretStore` (`aegisos/security/secrets.py`) encrypts API keys at rest via Windows DPAPI (`CryptProtectData`).
