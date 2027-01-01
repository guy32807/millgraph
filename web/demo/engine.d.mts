export function createEngine(parts: {
  python: unknown;
  PGlite: unknown;
  Store: unknown;
  files: Record<string, string>;
  migrations: string[];
}): Promise<{
  ask(method: string, address: string, body?: string, tell?: (piece: string) => void, number?: number): Promise<{ status: number; text: string }>;
  leave(number: number): void;
  examples(): Promise<void>;
}>;
