/**
 * 安全域：移植 Django apps/secscan/services.py。
 * - DAST：ZAP 基线（守护进程 REST：接入 URL → 蜘蛛 → 被动扫描 → 告警），只打白名单目标；
 * - SAST：Semgrep CE（p/security-audit + p/secrets）；SCA：OSV-Scanner；密钥：Gitleaks
 *   （发现只记位置与规则，绝不落库密钥原文）；Nuclei 受控模板（四类标签、限速）。
 * 噪音治理：发现按指纹归一，与同项目同引擎的历史 ∪ 基线比对，只有「新增高危」自动建
 * 缺陷（标题去重）。引擎缺失一律 skipped 并写明装法；引擎查找现查现用：
 * 环境变量（设置即权威）→ platform/tools/<引擎>/ → PATH。
 */
import { Injectable } from '@nestjs/common';
import { createHash } from 'crypto';
import { existsSync, readdirSync, readFileSync, statSync } from 'fs';
import { homedir } from 'os';
import { join } from 'path';
import { PrismaService } from '../prisma/prisma.service';
import { ApiError } from '../common/api-exception.filter';
import { hostAllowed } from '../projects-ext/security-scan';
import { runProcess, whichSync } from '../projects-ext/util';
import { toolsDir } from '../perf/perf.service';

export const SEVERITY_ORDER: Record<string, number> = { high: 0, medium: 1, low: 2, info: 3 };

export function fingerprint(engine: string, rule: string, location: string, title: string): string {
  return createHash('sha256').update(`${engine}|${rule}|${location}|${title}`, 'utf-8').digest('hex').slice(0, 16);
}

const HTML_ENTITIES: Record<string, string> = {
  amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ',
};

/** html.unescape 的常用子集：命名实体 + 十进制/十六进制数字实体。 */
function htmlUnescape(text: string): string {
  return text.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]*);/g, (whole, body: string) => {
    if (body.startsWith('#x') || body.startsWith('#X')) {
      const code = parseInt(body.slice(2), 16);
      return Number.isNaN(code) ? whole : String.fromCodePoint(code);
    }
    if (body.startsWith('#')) {
      const code = parseInt(body.slice(1), 10);
      return Number.isNaN(code) ? whole : String.fromCodePoint(code);
    }
    return HTML_ENTITIES[body] ?? whole;
  });
}

/** 引擎原始说明去 HTML 标签、解实体、压空白、限长（与 Django _clean_text 对等）。 */
export function cleanText(value: any, limit: number): string {
  if (!value) return '';
  let text = String(value).replace(/<[^>]+>/g, ' ');
  text = htmlUnescape(text);
  text = text.replace(/[ \t]+/g, ' ').trim();
  return text.slice(0, limit);
}

export interface Finding {
  engine: string; rule: string; severity: string; title: string; location: string;
  description: string; evidence: string; solution: string; reference: string;
  fingerprint: string; ai?: Record<string, string>;
}

export function makeFinding(engine: string, rule: string, severity: string, title: string,
  location: string, description = '', evidence = '', solution = '', reference = ''): Finding {
  if (!(severity in SEVERITY_ORDER)) severity = 'info';
  return {
    engine, rule, severity, title, location,
    description: cleanText(description, 4000),
    evidence: cleanText(evidence, 1000),
    solution: cleanText(solution, 4000),
    reference: cleanText(reference, 2000),
    fingerprint: fingerprint(engine, rule, location, title),
  };
}

function findTool(envName: string, toolSub: string, exe: string): string | null {
  if (envName in process.env) {
    const p = process.env[envName];
    return p && existsSync(p) ? p : null;
  }
  const cand = join(toolsDir(), toolSub, exe);
  if (existsSync(cand)) return cand;
  return whichSync(exe);
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

@Injectable()
export class SecscanService {
  constructor(private readonly prisma: PrismaService) {}

  findSemgrep(): string | null { return findTool('SEMGREP_BIN', 'semgrep', 'semgrep'); }
  findOsv(): string | null { return findTool('OSV_SCANNER_BIN', 'osv-scanner', 'osv-scanner'); }
  findGitleaks(): string | null { return findTool('GITLEAKS_BIN', 'gitleaks', 'gitleaks'); }
  findNuclei(): string | null { return findTool('NUCLEI_BIN', 'nuclei', 'nuclei'); }

  // ------------------------------------------------------------ Semgrep
  private async runSemgrep(run: any, path: string): Promise<void> {
    const binary = this.findSemgrep();
    if (!binary) {
      run.status = 'skipped';
      run.note = '未找到 Semgrep：pip install semgrep 或 brew install semgrep，或设置 SEMGREP_BIN';
      return;
    }
    const proc = await runProcess(
      [binary, 'scan', '--config', 'p/security-audit', '--config', 'p/secrets', '--json', '--quiet', path],
      { timeoutSec: 600 });
    if (proc.timedOut) {
      throw new ApiError(`服务器内部错误：Command '${binary} scan' timed out after 600 seconds`, 500);
    }
    if ((proc.code !== 0 && proc.code !== 1) || !proc.stdout.trim()) {
      run.status = 'error';
      run.note = 'Semgrep 执行失败（退出码 ' + String(proc.code) + '）：' + (proc.stderr || '').slice(-800);
      return;
    }
    const data = JSON.parse(proc.stdout);
    const sevMap: Record<string, string> = { ERROR: 'high', WARNING: 'medium', INFO: 'low' };
    for (const r of data.results || []) {
      const extra = r.extra || {};
      const meta = extra.metadata || {};
      const location = `${r.path ?? ''}:${(r.start || {}).line ?? ''}`;
      const refs = meta.references || [];
      run.findings.push(makeFinding(
        'semgrep', r.check_id ?? '',
        sevMap[extra.severity ?? ''] ?? 'medium',
        String(extra.message || r.check_id || '').slice(0, 200), location,
        extra.message || '',
        `命中位置 ${location}，规则 ${r.check_id ?? ''}；置信度 ${meta.confidence ?? ''}、影响 ${meta.impact ?? ''}`,
        '',
        refs.slice(0, 5).map((x: any) => String(x)).join('\n')));
    }
    run.status = 'completed';
    run.note = `Semgrep 扫描完成（规则集 p/security-audit + p/secrets），发现 ${run.findings.length} 条`;
  }

  // ------------------------------------------------------------ OSV
  private osvSeverity(vuln: any): string {
    const specific = String((vuln.database_specific || {}).severity || '');
    const mapping: Record<string, string> = {
      CRITICAL: 'high', HIGH: 'high', MODERATE: 'medium', MEDIUM: 'medium', LOW: 'low',
    };
    if (specific.toUpperCase() in mapping) return mapping[specific.toUpperCase()];
    for (const sev of vuln.severity || []) {
      const score = String(sev.score || '');
      if (score.includes('/')) return 'medium';
    }
    return 'medium';
  }

  private findLockfiles(root: string): string[] {
    const NAMES = new Set(['package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'requirements.txt',
      'Pipfile.lock', 'poetry.lock', 'go.mod', 'Gemfile.lock', 'composer.lock', 'Cargo.lock']);
    const found: string[] = [];
    const scanDir = (d: string) => {
      let entries: string[];
      try {
        entries = readdirSync(d).sort();
      } catch {
        return;
      }
      for (const name of entries) {
        const full = join(d, name);
        try {
          if (statSync(full).isFile() && NAMES.has(name)) found.push(full);
        } catch { /* 忽略 */ }
      }
    };
    scanDir(root);
    try {
      for (const name of readdirSync(root).sort()) {
        const full = join(root, name);
        try {
          if (statSync(full).isDirectory() && name !== 'node_modules' && !name.startsWith('.')) {
            scanDir(full);
          }
        } catch { /* 忽略 */ }
      }
    } catch { /* 忽略 */ }
    return found.slice(0, 10);
  }

  private async runOsv(run: any, path: string): Promise<void> {
    const binary = this.findOsv();
    if (!binary) {
      run.status = 'skipped';
      run.note = '未找到 OSV-Scanner：从 GitHub google/osv-scanner releases 下载二进制放 '
        + 'platform/tools/osv-scanner/，或设置 OSV_SCANNER_BIN';
      return;
    }
    const lockfiles = this.findLockfiles(path);
    if (!lockfiles.length) {
      run.status = 'completed';
      run.note = '目标目录两层内未发现锁文件（package-lock.json / requirements.txt 等）：'
        + 'OSV 只对锁文件做依赖漏洞判定，本次无可扫对象';
      return;
    }
    const versionOut = (await runProcess([binary, '--version'], { timeoutSec: 30 })).stdout;
    const isV2 = versionOut.includes('version: 2') || versionOut.includes('osv-scanner 2');
    for (const lf of lockfiles) {
      const args = [binary, 'scan', ...(isV2 ? ['source'] : []), '--lockfile', lf, '--format', 'json'];
      const proc = await runProcess(args, { timeoutSec: 300 });
      if (proc.timedOut) {
        throw new ApiError(`服务器内部错误：Command '${binary} scan' timed out after 300 seconds`, 500);
      }
      if ((proc.code !== 0 && proc.code !== 1) || !proc.stdout.trim()) {
        run.status = 'error';
        run.note = `OSV-Scanner 扫描 ${lf} 失败（退出码 ` + String(proc.code) + '）：'
          + (proc.stderr || '').slice(-600);
        return;
      }
      const data = JSON.parse(proc.stdout);
      for (const result of data.results || []) {
        const source = (result.source || {}).path || lf;
        for (const pkg of result.packages || []) {
          const packageInfo = pkg.package || {};
          const label = `${packageInfo.name ?? ''}@${packageInfo.version ?? ''}（${packageInfo.ecosystem ?? ''}）`;
          for (const vuln of pkg.vulnerabilities || []) {
            const fixedVersions: string[] = [];
            for (const aff of vuln.affected || []) {
              for (const rng of aff.ranges || []) {
                for (const ev of rng.events || []) {
                  if (ev.fixed) fixedVersions.push(String(ev.fixed));
                }
              }
            }
            const refs = (vuln.references || []).filter((r: any) => r.url).map((r: any) => String(r.url));
            const aliases = vuln.aliases || [];
            let desc = vuln.details || vuln.summary || '';
            if (aliases.length) {
              desc = '别名：' + aliases.map((a: any) => String(a)).join('、') + '\n' + desc;
            }
            let solution = '';
            if (fixedVersions.length) {
              const maxFixed = fixedVersions.reduce((a, b) => (b > a ? b : a));
              const uniqSorted = [...new Set(fixedVersions)].sort();
              solution = `将 ${packageInfo.name ?? ''} 升级到 ${maxFixed} 或更高版本`
                + `（已知修复版本：${uniqSorted.join('、')}），并回归验证兼容性`;
            }
            run.findings.push(makeFinding(
              'osv', vuln.id ?? '', this.osvSeverity(vuln),
              String(vuln.summary || vuln.id || '').slice(0, 200),
              `${source} · ${label}`,
              desc,
              `锁文件 ${source} 中 ${label} 命中漏洞 ${vuln.id ?? ''}`,
              solution,
              refs.slice(0, 5).join('\n')));
          }
        }
      }
    }
    run.status = 'completed';
    run.note = `OSV-Scanner 扫描完成（锁文件 ${lockfiles.length} 个），发现 ${run.findings.length} 条依赖漏洞`;
  }

  // ------------------------------------------------------------ Gitleaks
  private async runGitleaks(run: any, path: string): Promise<void> {
    const binary = this.findGitleaks();
    if (!binary) {
      run.status = 'skipped';
      run.note = '未找到 Gitleaks：从 GitHub gitleaks/gitleaks releases 下载二进制放 '
        + 'platform/tools/gitleaks/，或设置 GITLEAKS_BIN';
      return;
    }
    const { mkdtempSync, rmSync } = await import('fs');
    const { tmpdir } = await import('os');
    const td = mkdtempSync(join(tmpdir(), 'sec_gl_'));
    try {
      const report = join(td, 'report.json');
      const proc = await runProcess(
        [binary, 'detect', '--source', path, '--no-git', '--redact',
          '--report-format', 'json', '--report-path', report, '--exit-code', '0'],
        { timeoutSec: 600 });
      if (proc.timedOut) {
        throw new ApiError(`服务器内部错误：Command '${binary} detect' timed out after 600 seconds`, 500);
      }
      if (proc.code !== 0) {
        run.status = 'error';
        run.note = 'Gitleaks 执行失败（退出码 ' + String(proc.code) + '）：' + (proc.stderr || '').slice(-800);
        return;
      }
      let items: any[] = [];
      if (existsSync(report)) {
        items = JSON.parse(readFileSync(report, 'utf-8') || '[]');
      }
      for (const it of items) {
        // 只记规则与位置，绝不保存 Secret/Match 原文
        const location = `${it.File ?? ''}:${it.StartLine ?? ''}`;
        run.findings.push(makeFinding(
          'gitleaks', it.RuleID ?? '', 'high',
          String(it.Description || it.RuleID || '').slice(0, 200), location,
          it.Description || '',
          `文件 ${location} 命中规则 ${it.RuleID ?? ''}（密钥原文已按策略打码、不落库）`,
          '立即轮换/吊销该密钥，改为环境变量或密钥管理服务注入，并从代码与版本历史中清除；平台不保存原文，需到源码位置人工核对确认'));
      }
    } finally {
      rmSync(td, { recursive: true, force: true });
    }
    run.status = 'completed';
    run.note = `Gitleaks 扫描完成，发现 ${run.findings.length} 处疑似密钥泄露（原文不落库）`;
  }

  // ------------------------------------------------------------ ZAP
  private zapBase(): string {
    return (process.env.ZAP_URL || 'http://127.0.0.1:8090').replace(/\/+$/, '');
  }

  private async zapGet(base: string, path: string, params: Record<string, string>): Promise<any> {
    const query = new URLSearchParams(params);
    if (process.env.ZAP_API_KEY) query.set('apikey', process.env.ZAP_API_KEY);
    const resp = await fetch(`${base}${path}?${query.toString()}`, {
      signal: AbortSignal.timeout(10000),
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status} for ${path}`);
    return resp.json();
  }

  private async runZap(run: any, url: string): Promise<void> {
    const base = this.zapBase();
    try {
      await this.zapGet(base, '/JSON/core/view/version', {});
    } catch {
      run.status = 'skipped';
      run.note = 'ZAP 守护进程不可达（' + base + '）：请先启动 ZAP——'
        + 'docker run -d -p 8090:8090 ghcr.io/zaproxy/zaproxy:stable zap.sh -daemon -port 8090 -host 0.0.0.0 '
        + "-config api.disablekey=true -config 'api.addrs.addr.name=.*' -config api.addrs.addr.regex=true"
        + '（必须带 api.addrs 放行：宿主机请求经 Docker 网关进入，默认只许 127.0.0.1 会被 ZAP 拒绝并断开），'
        + '或用桌面版以守护模式运行；守护地址可用 ZAP_URL 配置';
      return;
    }
    try {
      await this.zapGet(base, '/JSON/core/action/accessUrl', { url });
      const scan = await this.zapGet(base, '/JSON/spider/action/scan', { url });
      const scanId = scan.scan;
      for (let i = 0; i < 60; i++) {
        const status = await this.zapGet(base, '/JSON/spider/view/status', { scanId: String(scanId) });
        if (String(status.status) === '100') break;
        await sleep(2000);
      }
      for (let i = 0; i < 60; i++) {
        const left = await this.zapGet(base, '/JSON/pscan/view/recordsToScan', {});
        if (String(left.recordsToScan) === '0') break;
        await sleep(2000);
      }
      const alerts = (await this.zapGet(base, '/JSON/core/view/alerts', { baseurl: url })).alerts || [];
      const riskMap: Record<string, string> = {
        High: 'high', Medium: 'medium', Low: 'low', Informational: 'info',
      };
      for (const a of alerts) {
        const evidenceParts: string[] = [];
        if (a.param) evidenceParts.push('参数：' + String(a.param));
        if (a.evidence) evidenceParts.push('证据：' + String(a.evidence));
        if (a.attack) evidenceParts.push('攻击串：' + String(a.attack));
        let reference = a.reference || '';
        if (a.cweid && !['-1', '0'].includes(String(a.cweid))) {
          reference = (reference ? reference + '\n' : '') + `CWE-${a.cweid}`;
        }
        run.findings.push(makeFinding(
          'zap', String(a.pluginId ?? ''),
          riskMap[a.risk ?? ''] ?? 'info',
          String(a.alert || '').slice(0, 200), a.url || '',
          a.description || '',
          evidenceParts.join('；'),
          a.solution || '',
          reference));
      }
      run.status = 'completed';
      run.note = `ZAP 基线扫描完成（蜘蛛+被动扫描），告警 ${run.findings.length} 条`;
    } catch (exc: any) {
      run.status = 'error';
      run.note = `ZAP 扫描过程出错：${exc?.message ?? String(exc)}`;
    }
  }

  // ------------------------------------------------------------ Nuclei
  private nucleiTemplates(): string | null {
    if (process.env.NUCLEI_TEMPLATES) {
      const p = process.env.NUCLEI_TEMPLATES;
      try {
        return statSync(p).isDirectory() ? p : null;
      } catch {
        return null;
      }
    }
    for (const cand of [join(homedir(), 'nuclei-templates'), join(toolsDir(), 'nuclei', 'templates')]) {
      try {
        if (statSync(cand).isDirectory()) return cand;
      } catch { /* 继续 */ }
    }
    return null;
  }

  private async runNuclei(run: any, url: string): Promise<void> {
    const binary = this.findNuclei();
    if (!binary) {
      run.status = 'skipped';
      run.note = '未找到 Nuclei：从 GitHub projectdiscovery/nuclei releases 下载二进制放 '
        + 'platform/tools/nuclei/，或设置 NUCLEI_BIN';
      return;
    }
    const templates = this.nucleiTemplates();
    if (!templates) {
      run.status = 'skipped';
      run.note = '未找到 Nuclei 模板库：先运行一次 nuclei -update-templates 下载模板，'
        + '或把模板目录放 platform/tools/nuclei/templates，或设置 NUCLEI_TEMPLATES';
      return;
    }
    const args = [binary, '-u', url, '-t', templates,
      '-tags', 'exposure,misconfig,config,exposed-panel',
      '-rl', '30', '-timeout', '5', '-jsonl', '-silent', '-nc', '-duc'];
    const proc = await runProcess(args, { timeoutSec: 600 });
    if (proc.timedOut) {
      run.status = 'error';
      run.note = 'Nuclei 扫描超时（600s）：目标过大或模板过多，请缩小目标范围后重试';
      return;
    }
    const sevMap: Record<string, string> = {
      critical: 'high', high: 'high', medium: 'medium', low: 'low', info: 'info',
    };
    for (const rawLine of (proc.stdout || '').split('\n')) {
      const line = rawLine.trim();
      if (!line.startsWith('{')) continue;
      let obj: any;
      try {
        obj = JSON.parse(line);
      } catch {
        continue;
      }
      const info = obj.info || {};
      const refs = info.reference || [];
      const classification = info.classification || {};
      let reference = refs.slice(0, 5).map((x: any) => String(x)).join('\n');
      if (classification['cwe-id']) {
        reference = (reference ? reference + '\n' : '') + String(classification['cwe-id']).toUpperCase();
      }
      run.findings.push(makeFinding(
        'nuclei', obj['template-id'] || obj.template_id || '',
        sevMap[String(info.severity || '').toLowerCase()] ?? 'info',
        String(info.name || obj['template-id'] || '').slice(0, 200),
        obj['matched-at'] || obj.host || url,
        info.description || '',
        obj['curl-command'] || (obj['matcher-name'] ? '匹配器：' + String(obj['matcher-name']) : ''),
        info.remediation || '',
        reference));
    }
    run.status = 'completed';
    run.note = `Nuclei 受控模板扫描完成（标签 exposure/misconfig/config/exposed-panel），发现 ${run.findings.length} 条`;
  }

  // ------------------------------------------------------------ 缺陷
  private async nextDefectCode(projectId: number): Promise<string> {
    let n = (await this.prisma.defect.count({ where: { projectId } })) + 1;
    for (;;) {
      const code = `BUG-${String(n).padStart(3, '0')}`;
      const exists = await this.prisma.defect.findFirst({
        where: { projectId, code }, select: { id: true },
      });
      if (!exists) return code;
      n += 1;
    }
  }

  private async createSecurityDefect(project: any, finding: Finding, user: any) {
    const title = `[安全] ${finding.title}（${finding.location}）`.slice(0, 300);
    const existing = await this.prisma.defect.findFirst({
      where: { projectId: project.id, title, status: { notIn: ['closed', 'verified'] } },
      orderBy: { id: 'asc' },
    });
    if (existing) return { defect: existing, created: false };
    const defect = await this.prisma.defect.create({
      data: {
        projectId: project.id, code: await this.nextDefectCode(project.id), title,
        severity: 'critical', reporterId: user?.id ?? null, currentVersion: 1,
      },
    });
    let description = `安全扫描（${finding.engine}）新增高危发现。\n规则：${finding.rule}\n`
      + `位置：${finding.location}\n标题：${finding.title}`;
    if (finding.description) description += `\n\n【问题说明】${finding.description}`;
    if (finding.evidence) description += `\n\n【检测依据】${finding.evidence}`;
    if (finding.solution) description += `\n\n【解决建议】${finding.solution}`;
    if (finding.reference) description += `\n\n【参考】${finding.reference}`;
    description += '\n\n说明：仅「本次相对历史新增」的高危会自动建单；处置后请复扫确认。';
    await this.prisma.defectVersion.create({
      data: {
        defectId: defect.id, versionNo: 1, statusSnapshot: 'new', createdById: user?.id ?? null,
        description,
        reproduceSteps: [`运行 ${finding.engine} 扫描`, '查看 findings 中该指纹条目', '按规则修复后复扫'],
      },
    });
    return { defect, created: true };
  }

  // ------------------------------------------------------------ 基线
  async baselineKeys(projectId: number, engine: string): Promise<Set<string>> {
    const base = await this.prisma.secBaseline.findFirst({ where: { projectId, engine } });
    return new Set((base?.keys as string[] | undefined) || []);
  }

  async setBaseline(project: any, engine: string, user: any): Promise<number> {
    const latest = await this.prisma.securityRun.findFirst({
      where: { projectId: project.id, engine, status: 'completed' },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
    });
    if (!latest) return -1;
    const keys = [...new Set(
      ((latest.findings as any[]) || []).map((f) => f?.fingerprint).filter(Boolean),
    )].sort();
    await this.prisma.secBaseline.upsert({
      where: { projectId_engine: { projectId: project.id, engine } },
      create: { projectId: project.id, engine, keys, updatedById: user?.id ?? null },
      update: { keys, updatedById: user?.id ?? null },
    });
    return keys.length;
  }

  async baselinesSummary(project: any): Promise<Record<string, any>> {
    const rows = await this.prisma.secBaseline.findMany({ where: { projectId: project.id } });
    const out: Record<string, any> = {};
    for (const b of rows) {
      out[b.engine] = {
        count: ((b.keys as any[]) || []).length,
        updated_at: b.updatedAt ? b.updatedAt.toISOString() : null,
      };
    }
    return out;
  }

  // ------------------------------------------------------------ 编排
  async runSecurityScan(project: any, args: { engine: string; target: string; user?: any }): Promise<any> {
    const { engine, target, user } = args;
    const created = await this.prisma.securityRun.create({
      data: {
        projectId: project.id, engine, target, status: 'running',
        findings: [], newFindingKeys: [], defectCodes: [],
        createdById: user?.id ?? null,
      },
    });
    const run: any = {
      id: created.id, projectId: project.id, engine, target, status: 'running',
      findings: [] as Finding[], newFindingKeys: [] as string[], defectCodes: [] as string[],
      note: '', aiSummary: '', aiModel: '', aiAnalyzedAt: null as Date | null,
      createdAt: created.createdAt,
    };
    const save = async () => {
      await this.prisma.securityRun.update({
        where: { id: run.id },
        data: {
          status: run.status, findings: run.findings, newFindingKeys: run.newFindingKeys,
          defectCodes: run.defectCodes, note: run.note,
        },
      });
    };
    if (engine === 'zap' || engine === 'nuclei') {
      if (!hostAllowed(project, target)) {
        run.status = 'skipped';
        run.note = '目标不在授权白名单内：DAST 只允许项目 allowed_hosts 中的域名或本机/内网测试地址';
        await save();
        return run;
      }
      if (engine === 'zap') await this.runZap(run, target);
      else await this.runNuclei(run, target);
    } else {
      let isDir = false;
      try {
        isDir = statSync(target).isDirectory();
      } catch {
        isDir = false;
      }
      if (!isDir) {
        run.status = 'error';
        run.note = `源码目录不存在（路径是后端所在机器上的目录）：${target}`;
        await save();
        return run;
      }
      if (engine === 'semgrep') await this.runSemgrep(run, target);
      else if (engine === 'osv') await this.runOsv(run, target);
      else await this.runGitleaks(run, target);
    }
    run.findings.sort((a: Finding, b: Finding) =>
      (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9));
    if (run.status === 'completed') {
      const previous = await this.baselineKeys(project.id, engine);
      const oldRuns = await this.prisma.securityRun.findMany({
        where: { projectId: project.id, engine, status: 'completed', id: { not: run.id } },
        select: { findings: true },
      });
      for (const old of oldRuns) {
        for (const f of (old.findings as any[]) || []) {
          if (f?.fingerprint) previous.add(f.fingerprint);
        }
      }
      const newHigh: Finding[] = [];
      for (const f of run.findings) {
        if (!previous.has(f.fingerprint)) {
          run.newFindingKeys.push(f.fingerprint);
          if (f.severity === 'high') newHigh.push(f);
        }
      }
      for (const f of newHigh) {
        const { defect, created: wasCreated } = await this.createSecurityDefect(project, f, user);
        if (wasCreated) run.defectCodes.push(defect.code);
      }
      if (newHigh.length) {
        run.note += `；其中新增高危 ${newHigh.length} 条，已自动建缺陷 ${run.defectCodes.length} 个`;
      }
    }
    await save();
    return run;
  }

  async listRuns(projectId: number): Promise<any[]> {
    const rows = await this.prisma.securityRun.findMany({
      where: { projectId },
      orderBy: [{ createdAt: 'desc' }, { id: 'desc' }],
      take: 50,
    });
    const out: any[] = [];
    for (const r of rows) out.push(await this.serialize(r));
    return out;
  }

  async serialize(run: any): Promise<Record<string, any>> {
    const base = await this.baselineKeys(run.projectId, run.engine);
    const findings = ((run.findings as any[]) || []).map((f) => ({
      ...f, baselined: base.has(f?.fingerprint),
    }));
    const counts: Record<string, number> = {};
    for (const sev of ['high', 'medium', 'low', 'info']) {
      counts[sev] = ((run.findings as any[]) || []).filter((f) => f.severity === sev).length;
    }
    return {
      id: run.id, engine: run.engine, target: run.target, status: run.status,
      findings, new_finding_keys: run.newFindingKeys,
      defect_codes: run.defectCodes, note: run.note,
      counts,
      ai_summary: run.aiSummary ?? '', ai_model: run.aiModel ?? '',
      ai_analyzed_at: run.aiAnalyzedAt ? new Date(run.aiAnalyzedAt).toISOString() : null,
      created_at: run.createdAt ? new Date(run.createdAt).toISOString() : null,
    };
  }
}
