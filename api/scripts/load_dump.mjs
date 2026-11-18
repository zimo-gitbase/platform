/**
 * 把 dump_django.py 导出的 JSON 装入新后端数据库（DATABASE_URL 指向的目标库，
 * 正式迁移时应为 PostgreSQL；先 npx prisma db push 建好表）。
 * 用法：  cd api && DATABASE_URL=postgresql://... node scripts/load_dump.mjs scripts/dump.json
 * - 按 dump 文件顺序（已按外键依赖排序）逐表插入，保留原 id；
 * - 字段名自动映射：Django snake_case -> Prisma camelCase（FK 的 project_id -> projectId）；
 * - DateTime 字段按 Prisma DMMF 类型转为 Date；JSON 字段原样透传；
 * - PostgreSQL 时最后逐表校正 id 序列（setval），SQLite 时跳过；
 * - 目标表非空时拒绝执行（防误覆盖），除非加 --force（会先逐表清空，慎用）。
 */
import { readFileSync } from 'fs';
import { PrismaClient, Prisma } from '@prisma/client';

const file = process.argv[2] || 'scripts/dump.json';
const force = process.argv.includes('--force');
const prisma = new PrismaClient();

const snakeToCamel = (s) => s.replace(/_([a-z0-9])/g, (_, c) => c.toUpperCase());

async function main() {
  const dump = JSON.parse(readFileSync(file, 'utf8'));
  const models = {};
  for (const m of Prisma.dmmf.datamodel.models) models[m.name] = m;

  for (const [name, rows] of Object.entries(dump)) {
    const model = models[name];
    if (!model) { console.log(`skip ${name}: Prisma 无此模型`); continue; }
    const delegate = prisma[name[0].toLowerCase() + name.slice(1)];
    if (!delegate) { console.log(`skip ${name}: 无 delegate`); continue; }
    const existing = await delegate.count();
    if (existing > 0 && !force) {
      throw new Error(`目标表 ${name} 已有 ${existing} 行，拒绝装载（确认要覆盖请加 --force 先清空）`);
    }
    if (existing > 0 && force) await delegate.deleteMany({});
    if (!rows.length) { console.log(`${name}: 0`); continue; }
    const scalarFields = model.fields.filter((f) => f.kind === 'scalar');
    const data = rows.map((row) => {
      const out = {};
      for (const f of scalarFields) {
        let v = row[f.name];
        if (v === undefined) {
          // Django 侧字段名：camelCase -> snake_case；FK 标量在 .values() 里是 <snake>_id 已与上式一致
          const snake = f.name.replace(/[A-Z]/g, (c) => '_' + c.toLowerCase()).replace(/^_/, '');
          v = row[snake];
        }
        if (v === undefined || v === null) continue;
        if (f.type === 'DateTime') v = new Date(v);
        out[f.name] = v;
      }
      return out;
    });
    // 分批插入，避免单条 SQL 过大
    for (let i = 0; i < data.length; i += 200) {
      await delegate.createMany({ data: data.slice(i, i + 200) });
    }
    console.log(`${name}: ${data.length}`);
  }

  // PostgreSQL：校正各表 id 序列到当前最大值（SQLite 无序列概念，自动跳过）
  try {
    for (const name of Object.keys(dump)) {
      if (!models[name]) continue;
      await prisma.$executeRawUnsafe(
        `SELECT setval(pg_get_serial_sequence('"${name}"', 'id'), COALESCE((SELECT MAX(id) FROM "${name}"), 1))`,
      );
    }
    console.log('id 序列已校正（PostgreSQL）');
  } catch {
    console.log('跳过序列校正（非 PostgreSQL 或无序列）');
  }
}

main()
  .then(async () => { await prisma.$disconnect(); })
  .catch(async (e) => { console.error('装载失败：', e.message || e); await prisma.$disconnect(); process.exit(1); });
