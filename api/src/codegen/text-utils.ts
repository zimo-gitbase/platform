/**
 * Python 语义小工具：让 TS 生成的测试代码与 Django(Python) 生成结果逐字对等。
 * - pyRepr：等价 Python repr(str)（PO 代码与 conftest 里用到）。
 * - pyJsonDumps：等价 json.dumps(v, ensure_ascii=False)（容器分隔符为 ', ' 与 ': '）。
 * - pyInt：等价 Python int()（视图层 expected_status / version_no 的转换与报错）。
 */
import { ApiError } from '../common/api-exception.filter';

/** Python repr(str)：引号选择与转义规则照 CPython。 */
export function pyRepr(s: string): string {
  const hasSingle = s.includes("'");
  const hasDouble = s.includes('"');
  const quote = hasSingle && !hasDouble ? '"' : "'";
  let out = quote;
  for (const ch of s) {
    const code = ch.codePointAt(0) as number;
    if (ch === '\\') out += '\\\\';
    else if (ch === quote) out += '\\' + quote;
    else if (ch === '\n') out += '\\n';
    else if (ch === '\r') out += '\\r';
    else if (ch === '\t') out += '\\t';
    else if (
      code < 0x20 || code === 0x7f ||
      (code >= 0x80 && code <= 0xa0) || code === 0xad ||
      (code >= 0x200b && code <= 0x200f) || code === 0x2028 || code === 0x2029 ||
      code === 0xfeff
    ) {
      // CPython repr 对不可见字符用 \xXX(<=0xff) / \uXXXX / \UXXXXXXXX
      if (code <= 0xff) out += '\\x' + code.toString(16).padStart(2, '0');
      else if (code <= 0xffff) out += '\\u' + code.toString(16).padStart(4, '0');
      else out += '\\U' + code.toString(16).padStart(8, '0');
    } else out += ch;
  }
  return out + quote;
}

/** json.dumps(v, ensure_ascii=False)：标量与 JSON.stringify 一致，容器用 Python 分隔符。 */
export function pyJsonDumps(v: any): string {
  if (v === null || v === undefined) return 'null';
  if (typeof v === 'string') return JSON.stringify(v);
  if (typeof v === 'number' || typeof v === 'boolean') return JSON.stringify(v);
  if (Array.isArray(v)) return '[' + v.map((item) => pyJsonDumps(item)).join(', ') + ']';
  if (typeof v === 'object') {
    const parts = Object.entries(v).map(
      ([k, val]) => `${JSON.stringify(k)}: ${pyJsonDumps(val)}`,
    );
    return '{' + parts.join(', ') + '}';
  }
  return JSON.stringify(String(v));
}

/** Python int()：数字截断、十进制字符串解析；失败按 Django 中间件口径抛 500。 */
export function pyInt(v: any): number {
  if (typeof v === 'number') return Math.trunc(v);
  if (typeof v === 'boolean') return v ? 1 : 0;
  if (typeof v === 'string') {
    const t = v.trim();
    if (/^[+-]?\d+$/.test(t)) return parseInt(t, 10);
  }
  throw new ApiError(
    `服务器内部错误：invalid literal for int() with base 10: '${typeof v === 'string' ? v : String(v)}'`,
    500,
  );
}

/** case.code -> 文件/函数 slug：Python code.lower().replace('-', '_')。 */
export function caseSlug(code: string): string {
  return code.toLowerCase().replace(/-/g, '_');
}
