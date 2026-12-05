export class ValidationError extends Error {
  public readonly originalCause: unknown;

  public constructor(message: string, cause?: unknown) {
    super(message);
    this.name = "ValidationError";
    this.originalCause = cause;
  }
}

export type UnknownRecord = Record<string, unknown>;

export function readRecord(value: unknown, path: string): UnknownRecord {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ValidationError(`${path} must be an object`);
  }
  return value as UnknownRecord;
}

export function assertOnlyKeys(
  value: UnknownRecord,
  keys: readonly string[],
  path: string,
): void {
  const allowed = new Set(keys);
  const unknownKey = Object.keys(value).find((key) => !allowed.has(key));
  if (unknownKey !== undefined) {
    throw new ValidationError(`${path}.${unknownKey} is not allowed`);
  }
}

export function readString(value: unknown, path: string): string {
  if (typeof value !== "string") {
    throw new ValidationError(`${path} must be a string`);
  }
  return value;
}

export function readNonEmptyString(value: unknown, path: string): string {
  const result = readString(value, path);
  if (result.length === 0) {
    throw new ValidationError(`${path} must not be empty`);
  }
  return result;
}

export function readNullableString(value: unknown, path: string): string | null {
  return value === null ? null : readString(value, path);
}

export function readBoolean(value: unknown, path: string): boolean {
  if (typeof value !== "boolean") {
    throw new ValidationError(`${path} must be a boolean`);
  }
  return value;
}

export function readInteger(value: unknown, path: string): number {
  if (typeof value !== "number" || !Number.isSafeInteger(value)) {
    throw new ValidationError(`${path} must be a safe integer`);
  }
  return value;
}

export function readNonNegativeInteger(value: unknown, path: string): number {
  const result = readInteger(value, path);
  if (result < 0) {
    throw new ValidationError(`${path} must be non-negative`);
  }
  return result;
}

export function readPositiveInteger(value: unknown, path: string): number {
  const result = readInteger(value, path);
  if (result < 1) {
    throw new ValidationError(`${path} must be positive`);
  }
  return result;
}

export function readArray(value: unknown, path: string): readonly unknown[] {
  if (!Array.isArray(value)) {
    throw new ValidationError(`${path} must be an array`);
  }
  return value;
}

export function readDateTime(value: unknown, path: string): string {
  const result = readNonEmptyString(value, path);
  if (!Number.isFinite(Date.parse(result))) {
    throw new ValidationError(`${path} must be an ISO date-time`);
  }
  return result;
}

export function readLiteral<const Values extends readonly string[]>(
  value: unknown,
  values: Values,
  path: string,
): Values[number] {
  const result = readString(value, path);
  if (!values.includes(result)) {
    throw new ValidationError(`${path} has an unsupported value`);
  }
  return result;
}

export function parseJson(text: string, path: string): unknown {
  try {
    const value: unknown = JSON.parse(text);
    return value;
  } catch (error: unknown) {
    throw new ValidationError(`${path} is not valid JSON`, error);
  }
}
