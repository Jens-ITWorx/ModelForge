export interface ClientOptions { timeoutMs?: number; allowHttp?: boolean; }
export interface Connectivity { client_id: string; project_key: string | null; capability: string; connected: true; correlation_id: string; }
export class ModelForgeError extends Error {
  readonly code: string;
  readonly status: number;
  readonly correlationId: string | null;
  constructor(code: string, message: string, status?: number, correlationId?: string | null);
}
export class ModelForgeClient {
  readonly baseUrl: string;
  readonly capability: string;
  readonly timeoutMs: number;
  constructor(baseUrl: string, token: string, capability: string, options?: ClientOptions);
  static fromEnv(options?: ClientOptions): Promise<ModelForgeClient>;
  health(): Promise<Connectivity>;
  invoke<T = unknown>(payload: Record<string, unknown>): Promise<T>;
}
