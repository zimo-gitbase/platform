import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import { TraceabilityModule } from '../traceability/traceability.module';
import { DefectsController, ProjectDefectsController } from './defects.controller';
import { DefectsService } from './defects.service';
import { SuggestionsService } from './suggestions';

@Module({
  imports: [AuthModule, TraceabilityModule],
  controllers: [ProjectDefectsController, DefectsController],
  providers: [DefectsService, SuggestionsService],
  exports: [DefectsService],
})
export class DefectsModule {}
