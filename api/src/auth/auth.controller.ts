import { Body, Controller, Get, HttpCode, Post, Req, Res } from '@nestjs/common';
import { Response } from 'express';
import { AuthService } from './auth.service';

@Controller('auth')
export class AuthController {
  constructor(private readonly auth: AuthService) {}

  @Post('setup')
  async setup(@Body() body: any, @Res() res: Response) {
    const r = await this.auth.setup(body || {});
    return res.status(r.status).json(r.data);
  }

  @Post('login')
  @HttpCode(200)
  async login(@Body() body: any) {
    return this.auth.login(body || {});
  }

  @Post('logout')
  @HttpCode(200)
  async logout(@Req() req: any) {
    return this.auth.logout(req.headers?.authorization);
  }

  @Get('me')
  async me(@Req() req: any) {
    return this.auth.me(req.user ?? null);
  }

  @Get('users')
  async users() {
    return this.auth.listUsers();
  }

  @Post('users')
  async createUser(@Req() req: any, @Body() body: any, @Res() res: Response) {
    const r = await this.auth.createUser(req.user ?? null, body || {});
    return res.status(r.status).json(r.data);
  }
}
