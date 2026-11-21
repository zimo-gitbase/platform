import { All, Controller, Get, Req, Res } from '@nestjs/common';
import { Request, Response } from 'express';
import { ParityService } from './parity.service';

@Controller()
export class ParityController {
  constructor(private readonly parity: ParityService) {}

  @Get('parity/policy')
  policy() {
    return this.parity.getPolicy();
  }

  @All('projects/:projectId/assertions/generate')
  async assertions(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/exploratory/:action')
  async exploratory(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  // 能力自评已原生移植 → src/insights/capability-audit.ts（ProjectKnowledge + envcheck 探针），
  // 对应 @All('projects/:projectId/capability-audit') 已删除。
  // effectiveness / test-plan / process-audit / environment-check 同样已在 src/insights/，见 docs/nestjs-parity.md。

  // members 已原生移植：GET/POST/DELETE → src/projects/project-members.*（见 docs/nestjs-parity.md）。
  // environment-check 已原生移植 → src/insights/environment-check.ts（同上）。

  @All('projects/:projectId/scenarios/generate')
  async scenarios(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/test-levels')
  async testLevels(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('testcases/:caseId/assertions/:action')
  async caseAssertions(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('requirements/:reqId/regenerate')
  async regenerate(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('maintenance')
  async maintenance(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('scheduler/missed-runs')
  async schedulerMissedRuns(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/elements/desktop')
  async desktopElements(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/elements/page-object')
  async pageObjectExport(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('exploratory-runs/:runId')
  async exploratoryRun(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }
}
