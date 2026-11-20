import { All, Controller, Req, Res } from '@nestjs/common';
import { Request, Response } from 'express';
import { ParityService } from './parity.service';

@Controller()
export class ParityController {
  constructor(private readonly parity: ParityService) {}

  @All('projects/:projectId/assertions/generate')
  async assertions(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/exploratory/:action')
  async exploratory(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/capability-audit')
  async capabilityAudit(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/effectiveness')
  async effectiveness(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/test-plan')
  async testPlan(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/process-audit')
  async processAudit(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/members')
  async members(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/scenarios/generate')
  async scenarios(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/environment-check')
  async environment(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('projects/:projectId/test-levels')
  async testLevels(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('testcases/:caseId/assertions/:action')
  async caseAssertions(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('requirements/:reqId/regenerate')
  async regenerate(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('maintenance')
  async maintenance(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }

  @All('exploratory-runs/:runId')
  async exploratoryRun(@Req() req: Request, @Res() res: Response) { await this.parity.forward(req, res); }
}
