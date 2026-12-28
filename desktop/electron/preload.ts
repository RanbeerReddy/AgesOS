import { contextBridge, ipcRenderer } from "electron";

export interface IpcApiResponse {
  ok: boolean;
  status: number;
  data: unknown;
}

contextBridge.exposeInMainWorld("aegisos", {
  request: (payload: {
    method: string;
    path: string;
    body?: unknown;
  }): Promise<IpcApiResponse> => ipcRenderer.invoke("aegisos:request", payload),
  backendStatus: (): Promise<{ mode: string; error?: string }> =>
    ipcRenderer.invoke("aegisos:backend-status"),
});
