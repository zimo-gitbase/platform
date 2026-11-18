import { pbkdf2Sync, randomBytes, timingSafeEqual } from 'crypto';

/**
 * 与 Django 的 pbkdf2_sha256 密码格式互通：
 *   pbkdf2_sha256$<iterations>$<salt>$<base64 hash>
 * 这样 Django 库里的现有用户哈希迁到 PG 后可直接校验，新设密码两边也都能验。
 */
const ITERATIONS = 600000;

export function hashPassword(plain: string): string {
  const salt = randomBytes(12).toString('base64').replace(/=+$/, '');
  const hash = pbkdf2Sync(plain, salt, ITERATIONS, 32, 'sha256').toString('base64');
  return `pbkdf2_sha256$${ITERATIONS}$${salt}$${hash}`;
}

export function verifyPassword(plain: string, encoded: string): boolean {
  if (!encoded || encoded.startsWith('!')) return false; // Django 的不可用密码标记
  const parts = encoded.split('$');
  if (parts.length !== 4 || parts[0] !== 'pbkdf2_sha256') return false;
  const iterations = parseInt(parts[1], 10);
  if (!iterations) return false;
  const expected = Buffer.from(parts[3], 'base64');
  const actual = pbkdf2Sync(plain, parts[2], iterations, expected.length || 32, 'sha256');
  return actual.length === expected.length && timingSafeEqual(actual, expected);
}

/** Django setup_done 语义：存在设过真实密码的账号才算已初始化。 */
export function passwordIsSet(encoded: string | null | undefined): boolean {
  return !!encoded && !encoded.startsWith('!');
}
