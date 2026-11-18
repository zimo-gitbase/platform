import { CanActivate, ExecutionContext, Injectable } from '@nestjs/common';
import { AuthService } from './auth.service';
import { ApiError } from '../common/api-exception.filter';

/** 与 Django TokenAuthMiddleware 等价：
 * /api/auth/* 与 /api/health 放行；未初始化（无真实密码账号）时放行；
 * PLATFORM_AUTH_REQUIRED=0 时整体放行；其余请求必须带有效 Bearer Token，
 * 无效 → 401 {"error": "未登录或登录已失效，请重新登录"}。
 * 放行时也尽量解析用户（或兜底操作者）挂到 req.user，供业务使用。 */
@Injectable()
export class AuthGuard implements CanActivate {
  constructor(private readonly auth: AuthService) {}

  async canActivate(context: ExecutionContext): Promise<boolean> {
    const req = context.switchToHttp().getRequest();
    const path: string = req.path || '';
    const user = await this.auth.resolveToken(req.headers?.authorization);
    if (user) {
      req.user = user;
      return true;
    }
    const isPublic = path.startsWith('/api/auth/') || path.startsWith('/api/health');
    const required = process.env.PLATFORM_AUTH_REQUIRED !== '0';
    if (!required || isPublic || !(await this.auth.setupDone())) {
      req.user = user; // 只挂 Token 解析出的用户；操作者兜底由写路径按需取（见 AuthService.operator）
      return true;
    }
    throw new ApiError('未登录或登录已失效，请重新登录', 401);
  }
}
