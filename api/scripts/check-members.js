#!/usr/bin/env node
/**
 * 项目成员域契约自检：不连数据库，用 fake Prisma 注入 ProjectMembersService，
 * 逐键比对 Django apps/projects/views.py::project_members_view 的 GET/POST/DELETE 契约，
 * 并覆盖 403 / 404 / 400 / 500 全部分支。
 *
 * 用法（先构建，脚本只跑编译产物，不引入 ts-node）：
 *   cd api && npm run build && node scripts/check-members.js
 * 退出码：0=全通过，1=有断言失败，2=缺 dist/运行异常
 */
'use strict';
require('reflect-metadata');

const path = require('path');
const fs = require('fs');

const DIST_SERVICE = path.join(__dirname, '..', 'dist', 'projects', 'project-members.service.js');
const DIST_CONTROLLER = path.join(__dirname, '..', 'dist', 'projects', 'project-members.controller.js');
for (const file of [DIST_SERVICE, DIST_CONTROLLER]) {
  if (!fs.existsSync(file)) {
    console.error(`[check-members] 缺少编译产物 ${file}\n先执行：cd api && npm run build`);
    process.exit(2);
  }
}

const {
  ProjectMembersService, ROLE_CHOICES, pyInt,
} = require(DIST_SERVICE);
const { ProjectMembersController } = require(DIST_CONTROLLER);

// ---------------- fake 数据集 ----------------
const USERS = [
  { id: 1, username: 'steven', isSuperuser: false },
  { id: 2, username: 'amy', isSuperuser: false },
  { id: 3, username: 'bob', isSuperuser: false },
  { id: 4, username: 'carol', isSuperuser: false },
  { id: 5, username: 'dave', isSuperuser: true },
];
const U = Object.fromEntries(USERS.map((u) => [u.username, u]));

const PROJECTS = [
  { id: 1, name: '演示项目', key: 'DEMO', ownerId: 1 },
  { id: 2, name: '他人项目', key: 'OTHER', ownerId: 3 },
];

let SEQ = 4;
const MEMBERS = [
  { id: 1, projectId: 1, userId: 1, role: 'owner' },
  { id: 2, projectId: 1, userId: 2, role: 'admin' },
  { id: 3, projectId: 1, userId: 3, role: 'tester' },
  { id: 4, projectId: 2, userId: 1, role: 'viewer' },
];

const userIdOf = (username) => {
  const found = USERS.find((u) => u.username === username);
  return found ? found.id : 0;
};
const membersOf = (projectId) => MEMBERS.filter((m) => m.projectId === projectId).sort((a, b) => a.id - b.id);
const roleOf = (projectId, userId) => {
  const row = MEMBERS.find((m) => m.projectId === projectId && m.userId === userId);
  return row ? row.role : null;
};

const fake = {
  project: {
    async findUnique({ where, include }) {
      const project = PROJECTS.find((p) => p.id === where.id);
      if (!project) return null;
      const owner = USERS.find((u) => u.id === project.ownerId);
      return include && include.owner ? { ...project, owner } : { ...project };
    },
  },
  projectMember: {
    async findFirst({ where }) {
      const row = MEMBERS.find((m) => m.projectId === where.projectId && m.userId === where.userId);
      return row ? { ...row } : null;
    },
    async findMany({ where }) {
      return membersOf(where.projectId).map((m) => ({ ...m, user: USERS.find((u) => u.id === m.userId) }));
    },
    async create({ data }) {
      const row = { id: SEQ += 1, projectId: data.projectId, userId: data.userId, role: data.role };
      MEMBERS.push(row);
      return { ...row };
    },
    async update({ where, data }) {
      const row = MEMBERS.find((m) => m.id === where.id);
      Object.assign(row, data);
      return { ...row };
    },
    async deleteMany({ where }) {
      const before = MEMBERS.length;
      for (let i = MEMBERS.length - 1; i >= 0; i -= 1) {
        if (MEMBERS[i].projectId === where.projectId && MEMBERS[i].userId === where.userId) MEMBERS.splice(i, 1);
      }
      return { count: before - MEMBERS.length };
    },
  },
  user: {
    async findUnique({ where }) {
      const found = USERS.find((u) => u.username === where.username);
      return found ? { ...found } : null;
    },
  },
};

// ---------------- 断言工具 ----------------
let checks = 0;
let failures = 0;

function check(name, cond, detail) {
  checks += 1;
  if (cond) {
    console.log(`  ok   ${name}`);
  } else {
    failures += 1;
    console.error(`  FAIL ${name}${detail === undefined ? '' : ` → ${JSON.stringify(detail)}`}`);
  }
}

function keysOf(obj) {
  return Object.keys(obj || {}).sort().join(',');
}

function sameKeys(name, obj, expected) {
  const actual = keysOf(obj);
  const want = expected.slice().sort().join(',');
  check(`${name} 键集合一致`, actual === want, { actual, want });
}

/** 断言抛出 ApiError：状态码 + 文案逐字对齐 Django fail()。 */
async function expectError(name, fn, status, message) {
  try {
    await fn();
    checks += 1;
    failures += 1;
    console.error(`  FAIL ${name} → 未抛错（期望 ${status}）`);
  } catch (err) {
    const actual = err && err.getStatus ? err.getStatus() : -1;
    const body = err && err.getResponse ? err.getResponse() : {};
    const text = typeof body === 'string' ? body : (body && body.message);
    checks += 1;
    if (actual === status && (message === undefined || text === message)) {
      console.log(`  ok   ${name}`);
    } else {
      failures += 1;
      console.error(`  FAIL ${name} → 状态 ${actual} / 文案 ${JSON.stringify(text)}（期望 ${status} / ${JSON.stringify(message)}）`);
    }
  }
}

(async () => {
  const service = new ProjectMembersService(fake);

  // ================= GET =================
  console.log('\n[GET] project_members_view（成员可看，owner/admin/超管可管理）');
  sameKeys('ROLE_CHOICES 口径', Object.fromEntries(ROLE_CHOICES.map((r) => [r, 1])),
    ['owner', 'admin', 'tester', 'developer', 'viewer']);

  const asOwner = await service.list(1, U.steven);
  sameKeys('顶层', asOwner, ['members', 'can_manage', 'owner']);
  sameKeys('members[0]', asOwner.members[0], ['user_id', 'username', 'role']);
  check('members 数 = 3', asOwner.members.length === 3, asOwner.members.length);
  check('members 按 id 升序且 username 来自 select_related',
    JSON.stringify(asOwner.members.map((m) => [m.user_id, m.username, m.role]))
      === JSON.stringify([[1, 'steven', 'owner'], [2, 'amy', 'admin'], [3, 'bob', 'tester']]),
    asOwner.members);
  check('owner 为 project.owner.username', asOwner.owner === 'steven', asOwner.owner);
  check('项目 owner 的 can_manage = true', asOwner.can_manage === true, asOwner.can_manage);

  const asAdmin = await service.list(1, U.amy);
  check('admin 角色成员的 can_manage = true', asAdmin.can_manage === true, asAdmin.can_manage);

  const asTester = await service.list(1, U.bob);
  check('tester 角色成员可查看（不抛错）', Array.isArray(asTester.members), typeof asTester);
  check('tester 角色成员 can_manage = false', asTester.can_manage === false, asTester.can_manage);
  check('tester 也能看到完整 3 行', asTester.members.length === 3, asTester.members.length);

  const asSuper = await service.list(1, U.dave);
  check('超管（非成员）可查看且 can_manage = true', asSuper.can_manage === true && asSuper.members.length === 3);

  const asViewer = await service.list(2, U.steven);
  check('本项目 owner 在别的项目只是 viewer：can_manage = false', asViewer.can_manage === false, asViewer.can_manage);
  check('他人项目的 owner 取该项目 owner', asViewer.owner === 'bob', asViewer.owner);
  check('他人项目成员只有 1 行', asViewer.members.length === 1, asViewer.members.length);

  await expectError('非成员查看 → 403', () => service.list(1, U.carol), 403, '无权查看该项目成员');
  await expectError('项目不存在 → 404', () => service.list(999, U.steven), 404, '资源不存在：请检查 ID 是否正确');
  await expectError('无操作者（未登录）→ 403', () => service.list(1, null), 403, '未登录或登录已失效，请重新登录');

  // ================= POST =================
  console.log('\n[POST] update_or_create（201 新建 / 200 更新）');
  const created = await service.upsert(1, U.steven, { username: 'carol', role: 'viewer' });
  sameKeys('新建响应', created.data, ['user_id', 'username', 'role', 'created']);
  check('新建返回 201', created.status === 201, created.status);
  check('created = true', created.data.created === true, created.data.created);
  check('新建 user_id / username / role 正确',
    created.data.user_id === userIdOf('carol') && created.data.username === 'carol' && created.data.role === 'viewer',
    created.data);
  check('新建后落库 role = viewer', roleOf(1, userIdOf('carol')) === 'viewer', roleOf(1, userIdOf('carol')));

  const updated = await service.upsert(1, U.steven, { username: 'carol', role: 'tester' });
  check('同用户再提交返回 200', updated.status === 200, updated.status);
  check('created = false', updated.data.created === false, updated.data.created);
  check('role 被更新为 tester', updated.data.role === 'tester' && roleOf(1, userIdOf('carol')) === 'tester', updated.data);
  check('update_or_create 不产生重复行',
    MEMBERS.filter((m) => m.projectId === 1 && m.userId === userIdOf('carol')).length === 1);

  const byAdmin = await service.upsert(1, U.amy, { username: 'bob', role: 'developer' });
  check('admin 可改成员角色 → 200', byAdmin.status === 200 && byAdmin.data.role === 'developer', byAdmin);

  const bySuper = await service.upsert(1, U.dave, { username: 'carol', role: 'viewer' });
  check('超管可管理成员 → 200', bySuper.status === 200, bySuper.status);

  await expectError('tester 角色写操作 → 403', () => service.upsert(1, U.bob, { username: 'carol', role: 'viewer' }),
    403, '只有 Owner/管理员可以管理成员');
  await expectError('非成员写操作 → 403', () => service.upsert(1, U.carol, { username: 'bob', role: 'viewer' }),
    403, '只有 Owner/管理员可以管理成员');
  await expectError('role 不在 ROLE_CHOICES → 400（owner 写）',
    () => service.upsert(1, U.steven, { username: 'carol', role: 'boss' }), 400, 'role 不合法');
  await expectError('role 不在 ROLE_CHOICES → 400（越权前先判权限）',
    () => service.upsert(1, U.bob, { username: 'carol', role: 'boss' }), 403, '只有 Owner/管理员可以管理成员');
  await expectError('用户不存在 → 404', () => service.upsert(1, U.steven, { username: 'ghost', role: 'viewer' }),
    404, '用户不存在：ghost');
  await expectError('username 空 → 404（对齐 Django filter(username="")）',
    () => service.upsert(1, U.steven, { username: '   ', role: 'viewer' }), 404, '用户不存在：');
  await expectError('项目不存在 → 404', () => service.upsert(999, U.steven, { username: 'carol', role: 'viewer' }),
    404, '资源不存在：请检查 ID 是否正确');

  const defaultRole = await service.upsert(1, U.steven, { username: 'dave' });
  check('role 缺省为 tester', defaultRole.data.role === 'tester', defaultRole.data);
  check('role 缺省仍是 201/200 逻辑（dave 首次 → 201）', defaultRole.status === 201, defaultRole.status);
  const emptyRole = await service.upsert(1, U.steven, { username: 'bob', role: '' });
  check('role="" 视为缺省 tester（Django `or "tester"`）', emptyRole.data.role === 'tester', emptyRole.data);

  // ================= DELETE =================
  console.log('\n[DELETE] 不能移除 owner / 非成员 404 / 成功 {removed}');
  await expectError('tester 角色删除 → 403', () => service.remove(1, U.bob, { user_id: 2 }),
    403, '只有 Owner/管理员可以管理成员');
  await expectError('移除项目 owner → 400', () => service.remove(1, U.steven, { user_id: 1 }),
    400, '不能移除项目 Owner');
  await expectError('非成员 → 404', () => service.remove(1, U.steven, { user_id: 99 }),
    404, '该用户不是项目成员');
  await expectError('user_id 缺省（0）→ 404', () => service.remove(1, U.steven, {}),
    404, '该用户不是项目成员');
  await expectError('user_id 非数字 → 500（Django ValueError 口径）',
    () => service.remove(1, U.steven, { user_id: 'abc' }), 500,
    "服务器内部错误：invalid literal for int() with base 10: 'abc'");
  await expectError('项目不存在 → 404', () => service.remove(999, U.steven, { user_id: 4 }),
    404, '资源不存在：请检查 ID 是否正确');

  const removed = await service.remove(1, U.steven, { user_id: '4' });
  sameKeys('删除响应', removed, ['removed']);
  check('removed 回显整数 user_id（字符串入参被 int() 化）', removed.removed === 4, removed.removed);
  check('删除后不再出现在列表',
    (await service.list(1, U.steven)).members.every((m) => m.user_id !== 4));

  const removedAdmin = await service.remove(1, U.amy, { user_id: 2 });
  check('admin 可移除自己以外的成员 → removed = 2', removedAdmin.removed === 2, removedAdmin);

  const afterAll = await service.list(1, U.steven);
  check('剩余成员 = steven/bob/dave', JSON.stringify(afterAll.members.map((m) => m.username))
    === JSON.stringify(['steven', 'bob', 'dave']), afterAll.members);

  // ================= 控制器接线 =================
  console.log('\n[controller] 路由参数解析 + req.user 优先 + 状态码透出');
  const authCalls = { count: 0 };
  const controller = new ProjectMembersController(service, {
    async operator() { authCalls.count += 1; return U.steven; },
  });

  const viaRoute = await controller.list('1', {});
  check('GET 无 req.user 时回落到 auth.operator()', viaRoute.members.length === 3 && authCalls.count === 1, authCalls.count);
  check('GET 路由行为与 service 一致（can_manage 来自 owner）', viaRoute.can_manage === true, viaRoute.can_manage);

  await expectError('非整数 :projectId → 404（对齐 Django <int:>）',
    () => controller.list('abc', {}), 404, '资源不存在：请检查 ID 是否正确');
  await expectError('DELETE 非整数 :projectId → 404', () => controller.remove('x', { user: U.steven }, { user_id: 2 }),
    404, '资源不存在：请检查 ID 是否正确');

  const res = { code: 0, body: null, status(c) { this.code = c; return this; }, json(p) { this.body = p; return this; } };
  await controller.upsert('1', { user: U.steven }, { username: 'carol', role: 'admin' }, res);
  check('POST 新建经 res.status(201) 输出', res.code === 201, res.code);
  check('POST body 与 Django ok() 一致', JSON.stringify(res.body)
    === JSON.stringify({ user_id: 4, username: 'carol', role: 'admin', created: true }), res.body);

  const res2 = { code: 0, body: null, status(c) { this.code = c; return this; }, json(p) { this.body = p; return this; } };
  await controller.upsert('1', { user: U.steven }, { username: 'carol', role: 'viewer' }, res2);
  check('POST 更新经 res.status(200) 输出', res2.code === 200 && res2.body.created === false, { code: res2.code, body: res2.body });

  check('pyInt 复刻 Django int()（截断浮点/去空白）', pyInt(' 7 ') === 7 && pyInt(3.9) === 3 && pyInt(true) === 1);

  console.log(`\n[check-members] 共 ${checks} 项断言，${failures === 0 ? '全部通过' : `${failures} 项失败`}`);
  process.exit(failures === 0 ? 0 : 1);
})().catch((err) => {
  console.error('[check-members] 运行异常：', err);
  process.exit(2);
});
