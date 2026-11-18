/**
 * 临时环境配方服务：移植 Django apps/projects/envrecipes.py。
 * 校验 compose → 以项目命名空间 docker compose up/down。
 * Docker 不可用（未装/守护未运行）时明确回报 unavailable 与装法，绝不假装已启动。
 * compose 文件落在 platform/backend/.envrecipes/<recipe-id>/ 下（与 Django 侧同一目录，
 * 迁移期双后端共用），命名空间 platform-recipe-<id> 保证多配方互不干扰；
 * down 默认不带 -v（保留数据卷），显式要求才删卷。
 * 可用 PLATFORM_ENVRECIPES_DIR 覆盖根目录。
 *
 * compose YAML 解析沿用 PyYAML（经平台 Python 子进程调用，与 Django 同一解析器、
 * 同一报错文案）；Python 口径与 executions/provision 一致（PLATFORM_PYTHON，默认 python3）。
 */
import { existsSync, mkdirSync, writeFileSync } from 'fs';
import { dirname, join, resolve } from 'path';
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { notFound } from '../testcases/testcases.service';
import { pythonBin } from '../executions/provision';
import { isoOrNull, runProcess, valueError, whichSync } from './util';

const PARSE_SCRIPT = `
import sys, json
try:
    import yaml
except ImportError:
    sys.stdout.write(json.dumps({"kind": "missing"}))
    sys.exit(0)
try:
    doc = yaml.safe_load(sys.stdin.read())
except Exception as exc:
    sys.stdout.write(json.dumps({"kind": "parse_error", "message": str(exc)}))
    sys.exit(0)
sys.stdout.write(json.dumps({"kind": "ok", "doc": doc}, default=str))
`;

function recipeDir(recipeId: number): string {
  const root = process.env.PLATFORM_ENVRECIPES_DIR
    || resolve(__dirname, '..', '..', '..', 'backend', '.envrecipes');
  const dir = join(root, String(recipeId));
  mkdirSync(dir, { recursive: true });
  return dir;
}

function namespace(recipeId: number): string {
  return `platform-recipe-${recipeId}`;
}

export function serializeRecipe(recipe: any): Record<string, any> {
  return {
    id: recipe.id, name: recipe.name, compose_yaml: recipe.composeYaml,
    services: recipe.services, status: recipe.status, last_note: recipe.lastNote,
    created_at: isoOrNull(recipe.createdAt),
  };
}

@Injectable()
export class EnvRecipesService {
  constructor(private readonly prisma: PrismaService) {}

  /** 解析 compose 的服务清单（排序后返回）；失败按 Django ValueError 文案抛 500 口径。 */
  async parseServices(composeYaml: string): Promise<string[]> {
    const proc = await runProcess([pythonBin(), '-c', PARSE_SCRIPT], {
      timeoutSec: 30, input: composeYaml,
    });
    let payload: any = null;
    try {
      payload = JSON.parse((proc.stdout || '').trim());
    } catch {
      payload = null;
    }
    if (!payload || payload.kind === 'missing') {
      throw valueError('后端环境缺少 PyYAML，无法解析 compose：请 pip install pyyaml');
    }
    if (payload.kind === 'parse_error') {
      throw valueError(`compose YAML 解析失败：${payload.message}`);
    }
    const doc = payload.doc;
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)
      || !doc.services || typeof doc.services !== 'object' || Array.isArray(doc.services)
      || !Object.keys(doc.services).length) {
      throw valueError('compose 必须包含非空的 services 段');
    }
    return Object.keys(doc.services).sort();
  }

  /** docker 可用性三段探测：存在 -> compose v2 -> 守护运行（对齐 envrecipes._docker）。 */
  private async docker(): Promise<{ exe: string | null; err: string }> {
    const exe = whichSync('docker');
    if (!exe) return { exe: null, err: '未找到 docker：安装 Docker Desktop（Mac）或 docker engine 后重试' };
    const probe = await runProcess([exe, 'compose', 'version'], { timeoutSec: 20 });
    if (probe.code !== 0) return { exe: null, err: 'docker compose 子命令不可用（需要 Compose v2）' };
    const info = await runProcess([exe, 'info'], { timeoutSec: 20 });
    if (info.code !== 0) return { exe: null, err: 'Docker 守护进程未运行：先启动 Docker Desktop 再重试' };
    return { exe, err: '' };
  }

  private async save(recipe: any, status: string, lastNote: string): Promise<any> {
    return this.prisma.envRecipe.update({
      where: { id: recipe.id }, data: { status, lastNote },
    });
  }

  /** 配方列表：filter(project)[:30]，Meta.ordering=-created_at 已在查询层补回。 */
  async listRecipes(projectId: number): Promise<any[]> {
    return this.prisma.envRecipe.findMany({
      where: { projectId }, orderBy: [{ createdAt: 'desc' }, { id: 'desc' }], take: 30,
    });
  }

  /** 创建配方：校验 name/compose_yaml -> 解析服务清单 -> 落库（对齐 env_recipes_view POST）。 */
  async createRecipe(projectId: number, body: any, operator: any): Promise<any> {
    const data = body || {};
    const name = String(data.name || '').trim();
    const composeYaml = data.compose_yaml || '';
    if (!name || !String(composeYaml).trim()) {
      throw valueError('需要 name 与 compose_yaml');
    }
    const services = await this.parseServices(String(composeYaml));
    return this.prisma.envRecipe.create({
      data: {
        projectId, name, composeYaml: String(composeYaml),
        services: services as any, createdById: operator?.id ?? null,
      },
    });
  }

  async getRecipeOr404(recipeId: number): Promise<any> {
    const recipe = await this.prisma.envRecipe.findUnique({ where: { id: recipeId } });
    if (!recipe) throw notFound();
    return recipe;
  }

  async recipeUp(recipe: any): Promise<any> {
    const { exe, err } = await this.docker();
    if (!exe) return this.save(recipe, 'unavailable', err);
    const dir = recipeDir(recipe.id);
    const composeFile = join(dir, 'docker-compose.yml');
    mkdirSync(dirname(composeFile), { recursive: true });
    writeFileSync(composeFile, recipe.composeYaml, 'utf-8');
    const proc = await runProcess(
      [exe, 'compose', '-p', namespace(recipe.id), '-f', composeFile, 'up', '-d'],
      { timeoutSec: 900, cwd: dir },
    );
    if (proc.code === 0) {
      const services: string[] = Array.isArray(recipe.services) ? recipe.services : [];
      return this.save(recipe, 'running',
        `已启动服务：${services.join(', ')}（命名空间 ${namespace(recipe.id)}）`);
    }
    return this.save(recipe, 'error',
      'docker compose up 失败：' + (proc.stderr || proc.stdout || '').slice(-800));
  }

  async recipeDown(recipe: any, removeVolumes = false): Promise<any> {
    const { exe, err } = await this.docker();
    if (!exe) return this.save(recipe, 'unavailable', err);
    const dir = recipeDir(recipe.id);
    const composeFile = join(dir, 'docker-compose.yml');
    if (!existsSync(composeFile)) {
      writeFileSync(composeFile, recipe.composeYaml, 'utf-8');
    }
    const args = [exe, 'compose', '-p', namespace(recipe.id), '-f', composeFile, 'down'];
    if (removeVolumes) args.push('-v');
    const proc = await runProcess(args, { timeoutSec: 600, cwd: dir });
    if (proc.code === 0) {
      return this.save(recipe, 'idle',
        '已销毁环境' + (removeVolumes ? '（含数据卷）' : '（保留数据卷）'));
    }
    return this.save(recipe, 'error',
      'docker compose down 失败：' + (proc.stderr || proc.stdout || '').slice(-800));
  }
}
