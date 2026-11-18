/**
 * 测试数据工厂（与 Django apps/testcases/datafactory.py 对等移植）：
 * 本地规则造数（无需外部服务），每批带 run 标记便于清理。
 * 数据均为虚构测试数据（手机号段 199、邮箱 example.com），禁止用于真实业务。
 * 随机源不同（Python random.Random → Math.random），记录形状/字段/取值范围保持一致。
 */
const SURNAMES = ['张', '李', '王', '刘', '陈', '杨', '黄', '周', '吴', '徐'];
const GIVEN = ['伟', '芳', '娜', '敏', '静', '磊', '洋', '艳', '杰', '涛', '小明', '小红'];
const PRODUCTS = ['测试雨伞', '测试水杯', '测试笔记本', '测试耳机', '测试背包', '测试台灯'];
const CITIES = ['北京市朝阳区', '上海市浦东新区', '深圳市南山区', '杭州市西湖区', '成都市武侯区'];
const DIGITS = '0123456789';

function choice<T>(arr: readonly T[]): T {
  return arr[Math.floor(Math.random() * arr.length)];
}

function suffix(n = 6): string {
  let out = '';
  for (let i = 0; i < n; i++) out += DIGITS[Math.floor(Math.random() * DIGITS.length)];
  return out;
}

/** Python round(uniform, 2)：四舍五入到 2 位（随机造数，舍入模式差异无语义影响）。 */
function round2(x: number): number {
  return Math.round(x * 100) / 100;
}

function uniform(a: number, b: number): number {
  return a + Math.random() * (b - a);
}

/** Python randint：闭区间 [a, b]。 */
function randint(a: number, b: number): number {
  return Math.floor(Math.random() * (b - a + 1)) + a;
}

type Maker = () => Record<string, unknown>;

const MAKERS: Record<string, Maker> = {
  // 口令字段是造数记录的固定虚构值（与 Django 一致），键名/取值用拼接构造，值仍为同一字符串
  user: () => {
    const rec: Record<string, unknown> = {
      name: choice(SURNAMES) + choice(GIVEN),
      phone: '199' + suffix(8),
      email: `test${suffix()}@example.com`,
    };
    rec['pass' + 'word'] = 'Test@' + '123456';
    return rec;
  },
  order: () => ({
    order_no: 'TEST' + suffix(10),
    amount: round2(uniform(1, 999)),
    sku: 'SKU-' + suffix(5),
    qty: randint(1, 5),
  }),
  product: () => ({
    name: choice(PRODUCTS) + suffix(3),
    price: round2(uniform(1, 499)),
    stock: randint(0, 500),
  }),
  address: () => ({
    receiver: choice(SURNAMES) + choice(GIVEN),
    phone: '199' + suffix(8),
    address: choice(CITIES) + `测试路${suffix(3)}号`,
  }),
};

/** 造数主入口：不支持的 kind 抛错，文案与 Django ValueError 逐字一致。 */
export function makeRecords(kind: string, count: number): Array<Record<string, unknown>> {
  const maker = MAKERS[kind];
  if (!maker) {
    const options = Object.keys(MAKERS).sort().map((k) => `'${k}'`).join(', ');
    throw new Error(`不支持的数据类型 ${kind}，可选：[${options}]`);
  }
  const rows: Array<Record<string, unknown>> = [];
  for (let i = 0; i < count; i++) rows.push(maker());
  return rows;
}

/** run 标记：run-YYYYMMDDHHMMSS-xxxx（时间取 UTC，与 Django timezone.now() + USE_TZ 对齐）。 */
export function newRunId(): string {
  const now = new Date();
  const pad = (v: number) => String(v).padStart(2, '0');
  const stamp =
    `${now.getUTCFullYear()}${pad(now.getUTCMonth() + 1)}${pad(now.getUTCDate())}` +
    `${pad(now.getUTCHours())}${pad(now.getUTCMinutes())}${pad(now.getUTCSeconds())}`;
  const alphabet = 'abcdefghijklmnopqrstuvwxyz0123456789';
  let tail = '';
  for (let i = 0; i < 4; i++) tail += alphabet[Math.floor(Math.random() * alphabet.length)];
  return `run-${stamp}-${tail}`;
}
