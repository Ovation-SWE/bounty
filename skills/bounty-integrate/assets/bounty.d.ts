export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export interface Wallet {
  /** Points on Bounty's books (may be negative). */
  balance: number;
  /** Spends not yet sent. */
  queued: number;
  /** balance - queued */
  available: number;
  /** available > 0: when false, paid usage must stop. */
  canSpend: boolean;
  /** Points from tasks still awaiting review by the member's reviewer. */
  pending: number;
  asOf: string;
  /** True when this is the cached wallet because Bounty couldn't be reached. */
  offline: boolean;
}

export class BountyError extends Error {
  status?: number;
  constructor(message: string, status?: number);
}
export class NotPaired extends BountyError {}

export class MemoryStorage implements StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export interface BountyOptions {
  url: string;
  token?: string | null;
  /** Where the cached wallet and unsent spends live (localStorage works). Default: memory. */
  storage?: StorageLike;
  storageKey?: string;
  device?: string;
  fetch?: typeof fetch;
  /** Milliseconds. Default 10000. */
  timeout?: number;
  /** Path of the app API. Default "/api/v1". Point it at your own server's proxy (e.g. "/api/bounty") to keep the
   *  token server-side; a proxy should answer 502-504 when Bounty can't be reached (treated as offline). */
  prefix?: string;
  /** false: send no Authorization header and need no token (a proxy on your server adds it). Default true. */
  auth?: boolean;
}

export class Bounty {
  constructor(opts: BountyOptions);
  url: string;
  token: string | null;
  readonly paired: boolean;
  hello(): Promise<{ app: "bounty"; api: number }>;
  cached(): Wallet | null;
  wallet(): Promise<Wallet | null>;
  canSpend(opts?: { refresh?: boolean }): Promise<boolean>;
  spend(points: number, item?: string, opts?: { key?: string; at?: string; send?: boolean }): Promise<Wallet | null>;
  flush(): Promise<Wallet | null>;
  pair(appName: string): Promise<Pairing>;
}

export class Pairing {
  pairId: string;
  code: string;
  expiresIn: number;
  poll(): Promise<string | null>;
  wait(opts?: { timeout?: number; every?: number; signal?: AbortSignal }): Promise<string>;
}

export interface MeterOptions {
  minutesPerPoint?: number;
  pointsPerMinute?: number;
  item?: string;
  /** Seconds between spends. Default 60. */
  flushEvery?: number;
  onExhausted?: () => void;
  /** Seconds, monotonic. Default performance.now()/1000. */
  clock?: () => number;
}

export class Meter {
  constructor(bounty: Bounty, opts: MeterOptions);
  owed: number;
  running: boolean;
  remaining(): number;
  allowed(): boolean;
  start(): Promise<boolean>;
  update(): void;
  tick(seconds: number): void;
  stop(): Promise<void>;
  flush(): Promise<Wallet | null>;
}
