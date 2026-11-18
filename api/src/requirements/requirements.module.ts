import { Module } from '@nestjs/common';
import { AuthModule } from '../auth/auth.module';
import {
  ProjectRequirementsController,
  RequirementActionsController,
} from './requirements.controller';
import { RequirementsService } from './requirements.service';
import { CasegenService } from './casegen';

@Module({
  imports: [AuthModule],
  controllers: [ProjectRequirementsController, RequirementActionsController],
  providers: [RequirementsService, CasegenService],
  exports: [RequirementsService, CasegenService],
})
export class RequirementsModule {}
