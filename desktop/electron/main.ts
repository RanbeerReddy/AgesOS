import { app, BrowserWindow, ipcMain, session } from "electron";
import { ChildProcess, spawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = 8000;
const BACKEND_ORIGIN = `http://${BACKEND_HOST}:${BACKEND_PORT}`;
const PROJECT_ROOT = path.resolve(__dirname, "..", "..");
const TOKEN_FILE = path.join(PROJECT_ROOT, ".aegisos_operator_token");

const ALLOWED_ROUTES: Array<{ method: string; pattern: RegExp; operator?: boolean }> = [
  { method: "GET", pattern: /^\/health$/ },
  { method: "GET", pattern: /^\/agents$/ },
  { method: "POST", pattern: /^\/agents$/ },
  { method: "GET", pattern: /^\/agents\/\d+$/ },
  { method: "DELETE", pattern: /^\/agents\/\d+$/ },
  { method: "POST", pattern: /^\/agents\/\d+\/(start|pause|resume|stop)$/ },
  { method: "GET", pattern: /^\/agents\/\d+\/executions$/ },
  { method: "POST", pattern: /^\/agents\/\d+\/(executions|execute)$/ },
  { method: "GET", pattern: /^\/executions(\?.*)?$/ },
  { method: "GET", pattern: /^\/executions\/\d+$/ },
  { method: "GET", pattern: /^\/executions\/\d+\/events$/ },
  { method: "POST", pattern: /^\/executions\/\d+\/(recover|cancel)$/ },
  { method: "POST", pattern: /^\/executions\/\d+\/resolve$/, operator: true },
  { method: "GET", pattern: /^\/system\/(runtimes|scheduler|metrics|config)$/ },
  { method: "GET", pattern: /^\/system\/audit(\?.*)?$/ },
  { method: "GET", pattern: /^\/scheduler\/(tasks|stats|health)(\?.*)?$/ },
  { method: "DELETE", pattern: /^\/scheduler\/tasks\/[0-9a-fA-F-]+$/ },
  { method: "GET", pattern: /^\/approvals$/, operator: true },
  { method: "POST", pattern: /^\/approvals\/[0-9a-fA-F]+\/(approve|reject)$/, operator: true },
  { method: "GET", pattern: /^\/ai\/providers$/ },
  { method: "POST", pattern: /^\/ai\/providers\/select$/ },
  { method: "GET", pattern: /^\/ai\/providers\/[a-zA-Z0-9_]+\/models$/ },
  { method: "POST", pattern: /^\/ai\/providers\/nvidia_nim\/configure$/, operator: true },
  { method: "POST", pattern: /^\/ai\/providers\/ollama\/pull$/, operator: true },
  { method: "GET", pattern: /^\/native\/(health|system)$/ },
  { method: "GET", pattern: /^\/native\/processes(\?.*)?$/ },
  { method: "GET", pattern: /^\/agents\/\d+\/permissions$/ },
  { method: "POST", pattern: /^\/agents\/\d+\/permissions$/, operator: true },
  { method: "GET", pattern: /^\/security\/capabilities(\?.*)?$/ },
  { method: "POST", pattern: /^\/security\/capabilities$/, operator: true },
  { method: "POST", pattern: /^\/security\/capabilities\/[0-9a-fA-F-]+\/revoke$/, operator: true },
];

let mainWindow: BrowserWindow | null = null;
let ownedBackend: ChildProcess | null = null;
let managedToken: string | null = null;
let externalVerified = false;
let backendStatus: { mode: "managed" | "external" | "error"; error?: string } = {
  mode: "external",
};

function findRule(method: string, reqPath: string) {
  if (reqPath.includes("..") || reqPath.includes("://") || !reqPath.startsWith("/")) {
    return null;
  }
  return ALLOWED_ROUTES.find(
    (rule) => rule.method === method && rule.pattern.test(reqPath)
  ) ?? null;
}

function getOperatorToken(): string | null {
  if (managedToken) return managedToken;
  if (!externalVerified) return null;
  try {
    return fs.readFileSync(TOKEN_FILE, "utf-8").trim() || null;
  } catch {
    return null;
  }
}

async function isExpectedBackendRunning(): Promise<boolean> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    const resp = await fetch(`${BACKEND_ORIGIN}/health`, { signal: controller.signal });
    clearTimeout(timer);
    if (!resp.ok) return false;
    if (resp.headers.get("x-aegisos-service") !== "aegisos") return false;
    const data = (await resp.json()) as { status?: unknown };
    return data?.status === "ok";
  } catch {
    return false;
  }
}

async function verifyExternalBackendIdentity(): Promise<boolean> {
  let token: string;
  try {
    token = fs.readFileSync(TOKEN_FILE, "utf-8").trim();
    if (!token) return false;
  } catch {
    return false;
  }
  const nonce = crypto.randomBytes(24).toString("hex");
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1500);
    const resp = await fetch(
      `${BACKEND_ORIGIN}/system/identity?nonce=${encodeURIComponent(nonce)}`,
      { signal: controller.signal }
    );
    clearTimeout(timer);
    if (!resp.ok) return false;
    const data = (await resp.json()) as { service?: unknown; nonce_hmac?: unknown };
    if (data?.service !== "aegisos" || typeof data?.nonce_hmac !== "string") {
      return false;
    }
    const expected = crypto.createHmac("sha256", token).update(nonce).digest("hex");
    const a = Buffer.from(expected, "hex");
    const b = Buffer.from(data.nonce_hmac, "hex");
    return a.length === b.length && crypto.timingSafeEqual(a, b);
  } catch {
    return false;
  }
}

function resolveVenvPython(): string {
  const candidates =
    process.platform === "win32"
      ? [path.join(PROJECT_ROOT, ".venv", "Scripts", "python.exe")]
      : [path.join(PROJECT_ROOT, ".venv", "bin", "python")];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  throw new Error(`Python virtual environment not found at ${candidates[0]}`);
}

async function ensureBackendStarted(): Promise<void> {
  if (await isExpectedBackendRunning()) {
    externalVerified = await verifyExternalBackendIdentity();
    backendStatus = externalVerified
      ? { mode: "external" }
      : {
          mode: "external",
          error:
            "External backend detected, but cryptographic identity verification failed; operator credentials will not be sent.",
        };
    return;
  }
  externalVerified = false;
  try {
    const pythonExe = resolveVenvPython();
    const token = crypto.randomBytes(32).toString("base64url");
    managedToken = token;
    const child = spawn(
      pythonExe,
      [
        "-m",
        "uvicorn",
        "aegisos.main:app",
        "--host",
        BACKEND_HOST,
        "--port",
        String(BACKEND_PORT),
      ],
      {
        cwd: PROJECT_ROOT,
        stdio: "ignore",
        shell: false,
        windowsHide: true,
        env: {
          ...process.env,
          AEGISOS_OPERATOR_TOKEN: token,
        },
      }
    );
    ownedBackend = child;
    child.once("exit", () => {
      if (ownedBackend === child) {
        ownedBackend = null;
      }
    });

    const deadline = Date.now() + 20000;
    while (Date.now() < deadline) {
      if (!ownedBackend) {
        throw new Error("Backend process exited before becoming ready");
      }
      if (await isExpectedBackendRunning()) {
        backendStatus = { mode: "managed" };
        return;
      }
      await new Promise((r) => setTimeout(r, 400));
    }
    throw new Error("Timed out waiting for AegisOS backend readiness");
  } catch (err) {
    stopOwnedBackend();
    backendStatus = {
      mode: "error",
      error: err instanceof Error ? err.message : "Failed to start backend",
    };
  }
}

function stopOwnedBackend(): void {
  const child = ownedBackend;
  ownedBackend = null;
  if (!child || child.killed) return;
  try {
    child.kill("SIGTERM");
  } catch {
    // Ignore cleanup errors on exit
  }
}

function createWindow(): void {
  mainWindow = new BrowserWindow({
    width: 1366,
    height: 768,
    minWidth: 1024,
    minHeight: 640,
    backgroundColor: "#0d0f12",
    title: "AegisOS Control Center",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (!url.startsWith("file://")) {
      event.preventDefault();
    }
  });

  const indexPath = path.join(__dirname, "..", "dist", "index.html");
  void mainWindow.loadFile(indexPath);

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

app.whenReady().then(async () => {
  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    callback({
      responseHeaders: {
        ...details.responseHeaders,
        "Content-Security-Policy": [
          "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self';",
        ],
      },
    });
  });

  ipcMain.handle("aegisos:backend-status", (event) => {
    if (!mainWindow || event.sender !== mainWindow.webContents) {
      return { mode: "error", error: "Unauthorized IPC sender" };
    }
    return backendStatus;
  });

  ipcMain.handle(
    "aegisos:request",
    async (
      event,
      payload: { method?: unknown; path?: unknown; body?: unknown }
    ) => {
      if (!mainWindow || event.sender !== mainWindow.webContents) {
        return { ok: false, status: 403, data: { detail: "Unauthorized IPC sender" } };
      }
      const method = typeof payload?.method === "string" ? payload.method.toUpperCase() : "";
      const reqPath = typeof payload?.path === "string" ? payload.path : "";
      const rule = findRule(method, reqPath);
      if (!rule) {
        return { ok: false, status: 400, data: { detail: "Disallowed API request" } };
      }

      try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 30000);
        const headers: Record<string, string> = { Accept: "application/json" };
        if (rule.operator) {
          const token = getOperatorToken();
          if (!token) {
            clearTimeout(timer);
            return {
              ok: false,
              status: 403,
              data: { detail: "Backend identity unverified; operator credentials withheld" },
            };
          }
          headers["X-Operator-Token"] = token;
        }
        const init: RequestInit = { method, signal: controller.signal, headers };
        if (payload.body !== undefined && method !== "GET" && method !== "DELETE") {
          headers["Content-Type"] = "application/json";
          init.body = JSON.stringify(payload.body);
        }
        const resp = await fetch(`${BACKEND_ORIGIN}${reqPath}`, init);
        clearTimeout(timer);
        const text = await resp.text();
        let data: unknown = null;
        if (text) {
          try {
            data = JSON.parse(text);
          } catch {
            data = { detail: text };
          }
        }
        return { ok: resp.ok, status: resp.status, data };
      } catch (err) {
        return {
          ok: false,
          status: 0,
          data: {
            detail:
              err instanceof Error ? err.message : "Backend connection unavailable",
          },
        };
      }
    }
  );

  await ensureBackendStarted();
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("before-quit", () => {
  stopOwnedBackend();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    stopOwnedBackend();
    app.quit();
  }
});
