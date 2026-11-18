import { Controller, Get } from '@nestjs/common';
import { PrismaService } from './prisma/prisma.service';

/** 与 Django /api/health/ 对等：{status, database}。 */
@Controller('health')
export class HealthController {
  constructor(private readonly prisma: PrismaService) {}

  @Get()
  async health() {
    let dbOk = true;
    try {
      await this.prisma.$queryRaw`SELECT 1`;
    } catch {
      dbOk = false;
    }
    return { status: dbOk ? 'ok' : 'degraded', database: dbOk };
  }
}
