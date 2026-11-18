import 'reflect-metadata';
import { NestFactory } from '@nestjs/core';
import { AppModule } from './app.module';
import { ApiExceptionFilter } from './common/api-exception.filter';

async function bootstrap(): Promise<void> {
  const app = await NestFactory.create(AppModule);
  app.setGlobalPrefix('api');
  app.useGlobalFilters(new ApiExceptionFilter());
  const port = parseInt(process.env.API_PORT || '8002', 10);
  await app.listen(port, '127.0.0.1');
  // eslint-disable-next-line no-console
  console.log(`platform-api listening on http://127.0.0.1:${port}/api/health/`);
}

void bootstrap();
