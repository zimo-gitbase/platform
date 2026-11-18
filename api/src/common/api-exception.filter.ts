import { ArgumentsHost, Catch, ExceptionFilter, HttpException } from '@nestjs/common';

/** 与 Django fail() 对齐：任何错误统一返回 {"error": 文案}，状态码沿用异常自带值。 */
@Catch()
export class ApiExceptionFilter implements ExceptionFilter {
  catch(exception: unknown, host: ArgumentsHost): void {
    const ctx = host.switchToHttp();
    const response = ctx.getResponse();
    let status = 500;
    let message = '服务器内部错误';
    if (exception instanceof HttpException) {
      status = exception.getStatus();
      const body: any = exception.getResponse();
      message = typeof body === 'string' ? body : (body?.message ?? message);
      if (Array.isArray(message)) message = message[0];
    } else if (exception instanceof Error) {
      // 未预期的内部错误：记日志、对外只给通用文案（不外泄 Prisma/堆栈细节）
      // eslint-disable-next-line no-console
      console.error(exception);
    }
    response.status(status).json({ error: String(message) });
  }
}

/** 业务校验失败：与 Django 的 fail()/ValueError 通道一致（400 + error 文案）。 */
export class ApiError extends HttpException {
  constructor(message: string, status = 400) {
    super(message, status);
  }
}
