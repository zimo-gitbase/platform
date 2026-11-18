/**
 * 元素库服务：移植 Django apps/elements/services.py（upsert/截图挂载）与
 * views.py 的列表组装、删除、按元素生成用例逻辑。
 * 存储身份与 Django 一致：页面 = 项目 + sha256(page_key 或 url) 前 32 位；
 * 元素 = 页面 + sha256(名称|首个定位值) 前 32 位。截图存页面记录的
 * shotData 字段（JPEG base64），与 Django 的 TextField 存储完全一致，不落盘。
 */
import { Injectable } from '@nestjs/common';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { notFound } from '../testcases/testcases.service';
import { TestcasesService } from '../testcases/testcases.service';
import { CodegenService } from '../codegen/codegen.service';
import {
  baseOf, elementsForCode, fp, identityOf, inferPageRegions, pageUnits,
} from './elements.helpers';

type PageWithElements = {
  id: number; urlTemplate: string; title: string; name: string;
  clickPath: any; shotData: string; shotVp: any; updatedAt: Date;
  elements: Array<{
    id: number; name: string; semantic: string; locators: any;
    status: string; region: string; covered: boolean; box: any;
  }>;
};

@Injectable()
export class ElementsService {
  constructor(
    private readonly prisma: PrismaService,
    private readonly testcases: TestcasesService,
    private readonly codegen: CodegenService,
  ) {}

  async getProjectOr404(projectId: number) {
    const project = await this.prisma.project.findUnique({ where: { id: projectId } });
    if (!project) throw notFound();
    return project;
  }

  /**
   * 把一个页面/视图的元素幂等写入元素库（插件同步与自动爬取共用）。
   * page_key 是视图的唯一键：普通页面用网址，SPA 视图用「网址#内容签名」/
   * 抓取用「网址|点击路径 JSON」结构键。返回写入条数。
   */
  async upsertPageElements(
    project: { id: number },
    url: string,
    title: string,
    elements: Array<Record<string, any>>,
    opts: {
      name?: string; pageKey?: string; clickPath?: any; source?: string;
    } = {},
  ): Promise<number> {
    const name = opts.name ?? '';
    const pageKey = opts.pageKey ?? '';
    const clickPath = opts.clickPath;
    const source = opts.source ?? 'extension';
    const fingerprint = fp(pageKey || url);
    let page = await this.prisma.pageObject.findUnique({
      where: { projectId_pageFingerprint: { projectId: project.id, pageFingerprint: fingerprint } },
    });
    if (!page) {
      page = await this.prisma.pageObject.create({
        data: {
          projectId: project.id, pageFingerprint: fingerprint,
          urlTemplate: url, title: title || '', name: name || '',
          clickPath: clickPath ?? [], shotVp: [],
        },
      });
    } else {
      const data: Record<string, any> = {};
      if (url && page.urlTemplate !== url) data.urlTemplate = url;
      if (title && page.title !== title) data.title = title;
      if (name && page.name !== name) data.name = name;
      if (clickPath !== null && clickPath !== undefined
        && JSON.stringify(page.clickPath ?? []) !== JSON.stringify(clickPath)) {
        data.clickPath = clickPath;
      }
      if (Object.keys(data).length) {
        page = await this.prisma.pageObject.update({ where: { id: page.id }, data });
      }
    }
    let count = 0;
    for (const el of elements || []) {
      const locators = Array.isArray(el?.locators) ? el.locators : [];
      const elFp = fp(`${el?.name ?? ''}|${locators.length ? (locators[0]?.value ?? '') : ''}`);
      const data = {
        name: String(el?.name ?? '').slice(0, 200),
        semantic: String(el?.semantic ?? '').slice(0, 300),
        locators,
        source,
        status: 'valid',
        region: String(el?.region ?? '').slice(0, 20),
        covered: Boolean(el?.covered),
        box: el?.box ?? {},
      };
      await this.prisma.uiElement.upsert({
        where: { pageObjectId_fingerprint: { pageObjectId: page.id, fingerprint: elFp } },
        create: { pageObjectId: page.id, fingerprint: elFp, ...data },
        update: data,
      });
      count += 1;
    }
    return count;
  }

  /** 把抓取时的视图截图挂到对应 PageObject 上（按结构身份查页）。 */
  async setPageShot(project: { id: number }, pageKey: string, imageB64: string, vp: any): Promise<void> {
    if (!imageB64) return;
    await this.prisma.pageObject.updateMany({
      where: { projectId: project.id, pageFingerprint: fp(pageKey) },
      data: { shotData: imageB64, shotVp: vp ?? [] },
    });
  }

  /** 插件元素回传：幂等 upsert，返回 {page_id, synced}。 */
  async syncElements(data: any) {
    const projectId = Number(data?.project_id);
    const project = Number.isInteger(projectId)
      ? await this.prisma.project.findUnique({ where: { id: projectId } })
      : null;
    if (!project) throw notFound();
    const url = data?.url ?? '';
    if (!url) throw new ApiError('url 必填');
    const count = await this.upsertPageElements(
      project, url, data?.title ?? '', Array.isArray(data?.elements) ? data.elements : []);
    const page = await this.prisma.pageObject.findUnique({
      where: { projectId_pageFingerprint: { projectId: project.id, pageFingerprint: fp(url) } },
    });
    return { page_id: (page as any).id, synced: count };
  }

  private async loadPages(projectId: number): Promise<PageWithElements[]> {
    const pages = await this.prisma.pageObject.findMany({
      where: { projectId },
      orderBy: { id: 'asc' },
      include: { elements: { orderBy: { id: 'asc' } } },
    });
    return pages as unknown as PageWithElements[];
  }

  /** 与 list_elements 的全局框架计算同一口径：{base: 共有元素身份集合}。 */
  private computeShared(pages: PageWithElements[]): Map<string, Set<string>> {
    const bases = new Map<string, PageWithElements[]>();
    for (const page of pages) {
      const base = baseOf(page.urlTemplate);
      if (!bases.has(base)) bases.set(base, []);
      (bases.get(base) as PageWithElements[]).push(page);
    }
    const sharedIds = new Map<string, Set<string>>();
    for (const [base, plist] of bases) {
      const idsByPage = new Map(plist.map((p) => [
        p.id, new Set(p.elements.map((el) => identityOf(el))),
      ]));
      const units = pageUnits(plist, idsByPage);
      if (units.length < 2) continue;
      const counter = new Map<string, number>();
      for (const [, members] of units) {
        const seenHere = new Set<string>();
        for (const page of members) {
          for (const el of page.elements) {
            const identity = identityOf(el);
            if (!seenHere.has(identity)) {
              counter.set(identity, (counter.get(identity) ?? 0) + 1);
              seenHere.add(identity);
            }
          }
        }
      }
      const threshold = Math.max(2, Math.ceil(0.6 * units.length));
      const shared = new Set([...counter.entries()].filter(([, c]) => c >= threshold).map(([k]) => k));
      if (shared.size) sharedIds.set(base, shared);
    }
    return sharedIds;
  }

  /**
   * 按页面/视图分组返回；多视图共有的元素（页头/导航等全局框架）单独归组，
   * 各视图里只标 shared。字段与 Django list_elements 逐项一致。
   */
  async listElements(projectId: number) {
    await this.getProjectOr404(projectId);
    const pageObjs = await this.loadPages(projectId);
    // 每页元素行（附内部身份，组装后剥除）
    type Row = Record<string, any> & { _identity: string; _el: any; _page: any };
    const rowsByPage = new Map<number, Row[]>();
    for (const page of pageObjs) {
      rowsByPage.set(page.id, page.elements.map((el) => ({
        id: el.id, page: page.urlTemplate, name: el.name,
        semantic: el.semantic, locators: el.locators,
        status: el.status, region: el.region || '主体',
        covered: Boolean(el.covered), box: el.box ?? {},
        _identity: identityOf(el), _el: el, _page: page,
      })));
    }
    // 全局框架：同一 base 下出现在 >=60%「独立页面」里的元素即共有元素
    const bases = new Map<string, PageWithElements[]>();
    for (const page of pageObjs) {
      const base = baseOf(page.urlTemplate);
      if (!bases.has(base)) bases.set(base, []);
      (bases.get(base) as PageWithElements[]).push(page);
    }
    const sharedByBase = new Map<string, Row[]>();
    const sharedIds = new Map<string, Set<string>>();
    const idsByPage = new Map(pageObjs.map((p) => [
      p.id, new Set((rowsByPage.get(p.id) as Row[]).map((r) => r._identity)),
    ]));
    for (const [base, plist] of bases) {
      const units = pageUnits(plist, idsByPage);
      if (units.length < 2) continue;
      const counter = new Map<string, number>();
      const firstRow = new Map<string, Row>();
      for (const [, members] of units) {
        const seenHere = new Set<string>();
        for (const page of members) { // 本页（root）排第一，代表行取本页的干净副本
          for (const row of rowsByPage.get(page.id) as Row[]) {
            if (!seenHere.has(row._identity)) {
              counter.set(row._identity, (counter.get(row._identity) ?? 0) + 1);
              seenHere.add(row._identity);
            }
            if (!firstRow.has(row._identity)) firstRow.set(row._identity, row);
          }
        }
      }
      const threshold = Math.max(2, Math.ceil(0.6 * units.length));
      const shared = [...counter.entries()]
        .filter(([, c]) => c >= threshold)
        .map(([k]) => firstRow.get(k) as Row);
      if (shared.length) {
        sharedByBase.set(base, shared);
        sharedIds.set(base, new Set(shared.map((r) => r._identity)));
      }
    }
    // 区域定稿：按页做存量推断（div 侧边栏被标成主体的元素推断回导航/页头）
    for (const page of pageObjs) {
      const idsHere = sharedIds.get(baseOf(page.urlTemplate)) ?? new Set<string>();
      const inferred = inferPageRegions(
        page, page.elements as any, idsHere);
      for (const row of rowsByPage.get(page.id) as Row[]) {
        if (inferred.has(row._el.id)) row.region = inferred.get(row._el.id);
      }
    }
    const clean = (row: Row, shared: boolean) => {
      const { _identity, _el, _page, ...rest } = row;
      return { ...rest, shared };
    };
    const pages: Array<Record<string, any>> = [];
    const flat: Array<Record<string, any>> = [];
    for (const page of pageObjs) {
      const base = baseOf(page.urlTemplate);
      const idsHere = sharedIds.get(base) ?? new Set<string>();
      const els = (rowsByPage.get(page.id) as Row[]).map((row) => {
        const c = clean(row, idsHere.has(row._identity));
        flat.push(c);
        return c;
      });
      pages.push({
        id: page.id, name: page.name, url: page.urlTemplate,
        title: page.title, count: els.length, base,
        click_path: page.clickPath ?? [],
        has_shot: Boolean(page.shotData), shot_vp: page.shotVp ?? [],
        updated_at: page.updatedAt ? page.updatedAt.toISOString() : '',
        elements: els,
      });
    }
    const sharedGroups = [...sharedByBase.entries()].map(([base, rows]) => {
      const cleaned = rows.map((row) => clean(row, true));
      return { base, count: cleaned.length, elements: cleaned };
    });
    return { pages, elements: flat, shared_groups: sharedGroups };
  }

  /** 视图截图（JPEG base64 存于页面记录），返回原始字节。 */
  async pageScreenshot(projectId: number, pageId: number): Promise<Buffer> {
    const page = await this.prisma.pageObject.findFirst({
      where: { id: pageId, projectId },
    });
    if (!page) throw notFound();
    if (!page.shotData) throw new ApiError('该视图还没有截图（重新抓取后生成）', 404);
    return Buffer.from(page.shotData, 'base64');
  }

  /** 一键清空：删除本项目全部视图及其全部元素（含截图）。 */
  async deleteAllElements(projectId: number) {
    await this.getProjectOr404(projectId);
    const elements = await this.prisma.uiElement.count({
      where: { pageObject: { projectId } },
    });
    const pageCount = await this.prisma.pageObject.count({ where: { projectId } });
    await this.prisma.pageObject.deleteMany({ where: { projectId } });
    return { deleted_pages: pageCount, deleted_elements: elements };
  }

  /** 一键删除本项目全部「导航」区域元素（区域口径与列表接口一致，含按页推断）。 */
  async deleteNavigationElements(projectId: number) {
    await this.getProjectOr404(projectId);
    const pages = await this.loadPages(projectId);
    const sharedByBase = this.computeShared(pages);
    const ids: number[] = [];
    for (const page of pages) {
      const inferred = inferPageRegions(
        page, page.elements as any,
        sharedByBase.get(baseOf(page.urlTemplate)) ?? new Set<string>());
      for (const el of page.elements) {
        if ((inferred.get(el.id) ?? el.region) === '导航') ids.push(el.id);
      }
    }
    if (ids.length) {
      await this.prisma.uiElement.deleteMany({ where: { id: { in: ids } } });
    }
    return { deleted: ids.length };
  }

  /** 删除单个页面/视图及其全部元素。 */
  async deletePage(projectId: number, pageId: number) {
    const page = await this.prisma.pageObject.findFirst({
      where: { id: pageId, projectId },
    });
    if (!page) throw notFound();
    const count = await this.prisma.uiElement.count({ where: { pageObjectId: page.id } });
    await this.prisma.pageObject.delete({ where: { id: page.id } });
    return { deleted_page: pageId, deleted_elements: count };
  }

  /** 从元素库生成 UI 用例 + PO 代码：选一个页面（或指定元素）一键成用例。 */
  async generateCase(projectId: number, data: any, operator: any) {
    await this.getProjectOr404(projectId);
    const where: Record<string, any> = { pageObject: { projectId } };
    if (Array.isArray(data?.element_ids) && data.element_ids.length) {
      where.id = { in: data.element_ids.map((v: any) => Number(v)) };
    } else if (data?.page_id) {
      where.pageObjectId = Number(data.page_id);
    }
    const elements = await this.prisma.uiElement.findMany({
      where, orderBy: { id: 'asc' }, include: { pageObject: true },
    });
    if (!elements.length) {
      throw new ApiError('没有可选元素：先用浏览器插件同步元素到元素库');
    }
    const page = elements[0].pageObject;
    const pageName = String(data?.page_name || '').replace(/[^0-9a-zA-Z]/g, '') || 'Main';
    const title = data?.title || `UI 用例-${page.title || page.urlTemplate}`.slice(0, 200);
    const created = await this.testcases.createTestcase(
      projectId, { title, kind: 'ui' }, operator);
    const artifact = await this.codegen.generate(created.id, {
      elements: elementsForCode(elements as any),
      page_name: pageName,
      language: data?.language || 'py',
    }, operator);
    return {
      testcase_id: created.id, code: created.code, artifact_id: artifact.artifact_id,
      language: artifact.language, file_path: artifact.file_path,
      page_url: page.urlTemplate, elements_used: elements.length,
    };
  }
}
