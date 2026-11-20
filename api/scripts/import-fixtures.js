#!/usr/bin/env node
/**
 * 把 Django `manage.py export_nest_fixtures` 导出的 JSON 幂等导入 NestJS（Prisma/PostgreSQL）。
 *
 * 用法：
 *   cd api
 *   DATABASE_URL=postgresql://postgres:platform@127.0.0.1:5433/platform_nest \
 *     node scripts/import-fixtures.js --in /tmp/nest-fixtures.json
 *   # 只看计划不写库：
 *   node scripts/import-fixtures.js --in /tmp/nest-fixtures.json --dry-run
 *
 * 幂等策略（重复执行结果不变）：
 *   projects      按 key 查，缺则建（owner 取首个用户；全新库没有任何用户时创建占位 owner）
 *   knowledge     按 projectId（unique）upsert
 *   testcases     按 (projectId, code) upsert，只同步 tags（缺失时以 code 占位 title、kind=other）
 *   defects       按 (projectId, code) upsert，同步 source/severity/status（同样以 code 占位 title）
 *   testLevelRuns 没有自然唯一键：按全字段 + createdAt 查重，存在则跳过
 *   caseReviews   按 (caseId, action, note, createdAt) 查重，存在则跳过；reviewer 按 username 解析
 *
 * 不导入凭据：sources.db_path 是 Django 侧密文，原样存；项目 db_url 不导出也不同步。
 */
'use strict';

const fs = require('fs');
const path = require('path');

function parseArgs(argv) {
  const args = { in: '', dryRun: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--in' || arg === '-i') args.in = argv[++i] || '';
    else if (arg === '--dry-run') args.dryRun = true;
    else if (arg === '--help' || arg === '-h') {
      console.log('node scripts/import-fixtures.js --in <fixtures.json> [--dry-run]');
      process.exit(0);
    } else if (!args.in && !arg.startsWith('-')) args.in = arg;
  }
  return args;
}

function die(message) {
  console.error(`[import-fixtures] ${message}`);
  process.exit(1);
}

function iso(value) {
  return value ? new Date(value).toISOString() : '';
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.in) die('缺少 --in <fixtures.json>（先用 manage.py export_nest_fixtures 导出）');
  if (!process.env.DATABASE_URL) {
    die('缺少 DATABASE_URL（例：postgresql://postgres:platform@127.0.0.1:5433/platform_nest）');
  }
  const file = path.resolve(args.in);
  if (!fs.existsSync(file)) die(`文件不存在：${file}`);

  const payload = JSON.parse(fs.readFileSync(file, 'utf8'));
  const REQUIRED = ['projects', 'knowledge', 'testcases', 'defects', 'testLevelRuns', 'caseReviews'];
  const missing = REQUIRED.filter((key) => !Array.isArray(payload[key]));
  if (missing.length) die(`JSON 结构不对，缺少数组键：${missing.join(', ')}`);

  const { PrismaClient } = require('@prisma/client');
  const prisma = new PrismaClient();
  const summary = {
    projects: { created: 0, matched: 0 },
    knowledge: { created: 0, updated: 0 },
    testcases: { created: 0, updated: 0 },
    defects: { created: 0, updated: 0 },
    testLevelRuns: { created: 0, skipped: 0 },
    caseReviews: { created: 0, skipped: 0, missingCase: 0, missingReviewer: 0 },
  };

  try {
    // ---------- 项目：Django id → Nest id 映射 ----------
    let owner = await prisma.user.findFirst({ orderBy: { id: 'asc' } });
    if (!owner && !args.dryRun) {
      owner = await prisma.user.create({
        data: {
          username: 'fixture-import',
          password: '!',
          isStaff: true,
          email: '',
        },
      });
      console.log(`[import-fixtures] 全新库没有任何用户，已创建占位 owner：${owner.username}(id=${owner.id})`);
    }
    if (!owner) owner = { id: 0, username: '(dry-run)' };

    const projectIdByDjangoId = new Map();
    for (const item of payload.projects) {
      const existing = await prisma.project.findUnique({ where: { key: item.key } });
      if (existing) {
        projectIdByDjangoId.set(item.id, existing.id);
        summary.projects.matched += 1;
        continue;
      }
      if (args.dryRun) {
        projectIdByDjangoId.set(item.id, `dry:${item.key}`);
        summary.projects.created += 1;
        continue;
      }
      const created = await prisma.project.create({
        data: { key: item.key, name: item.name || item.key, ownerId: owner.id },
      });
      projectIdByDjangoId.set(item.id, created.id);
      summary.projects.created += 1;
    }
    const resolveProject = (djangoId) => projectIdByDjangoId.get(djangoId);

    // ---------- 知识库（projectId unique → upsert） ----------
    for (const item of payload.knowledge) {
      const projectId = resolveProject(item.projectId);
      if (projectId === undefined) {
        console.warn(`[import-fixtures] knowledge.projectId=${item.projectId} 不在 projects 列表，跳过`);
        continue;
      }
      if (args.dryRun) {
        summary.knowledge.updated += 1;
        continue;
      }
      const data = {
        sections: item.sections ?? {},
        sources: item.sources ?? {},
        status: item.status || 'ready',
        version: Number(item.version) || 1,
      };
      const before = await prisma.projectKnowledge.findUnique({ where: { projectId } });
      await prisma.projectKnowledge.upsert({
        where: { projectId },
        create: { projectId, ...data },
        update: data,
      });
      if (before) summary.knowledge.updated += 1;
      else summary.knowledge.created += 1;
    }

    // ---------- 用例标签 ----------
    for (const item of payload.testcases) {
      const projectId = resolveProject(item.projectId);
      if (projectId === undefined) continue;
      if (args.dryRun) {
        summary.testcases.updated += 1;
        continue;
      }
      const before = await prisma.testCase.findUnique({
        where: { projectId_code: { projectId, code: item.code } },
      });
      await prisma.testCase.upsert({
        where: { projectId_code: { projectId, code: item.code } },
        create: {
          projectId, code: item.code, title: item.code, kind: 'other',
          tags: item.tags ?? [],
        },
        update: { tags: item.tags ?? [] },
      });
      if (before) summary.testcases.updated += 1;
      else summary.testcases.created += 1;
    }

    // ---------- 缺陷来源 ----------
    for (const item of payload.defects) {
      const projectId = resolveProject(item.projectId);
      if (projectId === undefined) continue;
      if (args.dryRun) {
        summary.defects.updated += 1;
        continue;
      }
      const before = await prisma.defect.findUnique({
        where: { projectId_code: { projectId, code: item.code } },
      });
      await prisma.defect.upsert({
        where: { projectId_code: { projectId, code: item.code } },
        create: {
          projectId, code: item.code, title: item.code,
          source: item.source || 'manual',
          severity: item.severity || 'major',
          status: item.status || 'new',
        },
        update: { source: item.source || 'manual' },
      });
      if (before) summary.defects.updated += 1;
      else summary.defects.created += 1;
    }

    // ---------- 测试级别运行（无自然唯一键 → 查重后插入） ----------
    for (const item of payload.testLevelRuns) {
      const projectId = resolveProject(item.projectId);
      if (projectId === undefined) continue;
      const createdAt = item.createdAt ? new Date(item.createdAt) : new Date();
      if (Number.isNaN(createdAt.getTime())) {
        console.warn(`[import-fixtures] testLevelRun.createdAt 非法，跳过：${item.createdAt}`);
        continue;
      }
      const where = {
        projectId,
        level: item.level,
        source: item.source || 'junit',
        total: Number(item.total) || 0,
        passed: Number(item.passed) || 0,
        failed: Number(item.failed) || 0,
        skipped: Number(item.skipped) || 0,
        durationMs: Number(item.durationMs) || 0,
      };
      const existing = await prisma.testLevelRun.findFirst({ where: { ...where, createdAt } });
      if (existing || args.dryRun) {
        summary.testLevelRuns.skipped += 1;
        continue;
      }
      await prisma.testLevelRun.create({ data: { ...where, createdAt } });
      summary.testLevelRuns.created += 1;
    }

    // ---------- 用例评审 ----------
    for (const item of payload.caseReviews) {
      const projectId = resolveProject(item.projectId);
      if (projectId === undefined) continue;
      const testcase = await prisma.testCase.findUnique({
        where: { projectId_code: { projectId, code: item.caseCode } },
      });
      if (!testcase) {
        summary.caseReviews.missingCase += 1;
        continue;
      }
      let reviewerId = null;
      if (item.reviewer) {
        const reviewer = await prisma.user.findUnique({ where: { username: item.reviewer } });
        if (reviewer) reviewerId = reviewer.id;
        else summary.caseReviews.missingReviewer += 1;
      }
      const createdAt = item.createdAt ? new Date(item.createdAt) : new Date();
      if (Number.isNaN(createdAt.getTime())) continue;
      const where = { caseId: testcase.id, action: item.action, note: item.note || '', createdAt };
      const existing = await prisma.caseReview.findFirst({ where });
      if (existing || args.dryRun) {
        summary.caseReviews.skipped += 1;
        continue;
      }
      await prisma.caseReview.create({ data: { ...where, reviewerId } });
      summary.caseReviews.created += 1;
    }

    // ---------- 结果 ----------
    console.log(`[import-fixtures] ${args.dryRun ? '（dry-run，未写库）' : '导入完成'}`);
    for (const [key, counts] of Object.entries(summary)) {
      const parts = Object.entries(counts).map(([k, v]) => `${k}=${v}`);
      console.log(`  ${key}: ${parts.join(' ')}`);
    }
    if (!args.dryRun) {
      const totals = {
        projects: await prisma.project.count(),
        knowledge: await prisma.projectKnowledge.count(),
        testcases: await prisma.testCase.count(),
        defects: await prisma.defect.count(),
        testLevelRuns: await prisma.testLevelRun.count(),
        caseReviews: await prisma.caseReview.count(),
      };
      console.log(`  Nest 库现有行数：${Object.entries(totals).map(([k, v]) => `${k}=${v}`).join(' ')}`);
      const sample = await prisma.projectKnowledge.findMany({
        select: { projectId: true, version: true, status: true, createdAt: true },
        orderBy: { projectId: 'asc' },
      });
      for (const row of sample) {
        console.log(`  knowledge projectId=${row.projectId} version=${row.version} `
          + `status=${row.status} createdAt=${iso(row.createdAt)}`);
      }
    }
  } finally {
    await prisma.$disconnect();
  }
}

main().catch((err) => {
  console.error('[import-fixtures] 运行异常：', err && err.message ? err.message : err);
  process.exit(1);
});
