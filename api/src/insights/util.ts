/**
 * insights 域内部口径工具：与 Django 输出格式对齐（round / isoformat / 数组兜底）。
 * 只做格式化，不产生任何业务数字。
 */

/** Python round(x, 1) 的等价近似：保留 1 位小数（十进制四舍五入）。 */
export function round1(value: number): number {
  return Math.round((value + Number.EPSILON) * 10) / 10;
}

/** JSON 取值转数组：null / 非数组 → []（与 Django 侧 `or []` 同义）。 */
export function asArray<T = any>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

/** JSON 取值转对象：null / 非对象 → {}（与 Django 侧 `or {}` 同义）。 */
export function asObject(value: unknown): Record<string, any> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, any>)
    : {};
}

/**
 * Django `datetime.isoformat()` 的对等格式（USE_TZ=True，库里是 UTC）：
 * 2026-11-20T02:00:00+00:00（毫秒为 0 时省略小数位，时区写 +00:00）。
 */
export function djangoIso(value: Date | string | null | undefined): string {
  if (!value) return '';
  const base = new Date(value).toISOString().replace(/\.\d{3}Z$/, '');
  return `${base}+00:00`;
}

/** Django `DateField.__str__()` 的对等格式：2026-11-20。 */
export function dateOnly(value: Date | string | null | undefined): string {
  if (!value) return '';
  return new Date(value).toISOString().slice(0, 10);
}
