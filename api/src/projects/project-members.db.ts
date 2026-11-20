/**
 * 项目成员域用到的 Prisma 委托子集（结构化接口）。
 * 目的：service 只依赖这几个方法，校验脚本可注入 fake 而不需要数据库
 * （与 src/insights/db.ts 同一套做法）。
 *
 * 覆盖 Django apps/projects/views.py::project_members_view 的全部查询：
 *   Project.objects.get(id=...)                    → project.findUnique
 *   ProjectMember.objects.filter(project,user).first() → projectMember.findFirst
 *   project.members.select_related("user").all()   → projectMember.findMany
 *   get_user_model().objects.filter(username=..)   → user.findUnique
 *   update_or_create → projectMember.findFirst + update / create
 *   queryset.delete() → projectMember.deleteMany
 */
export interface ProjectMembersDb {
  project: {
    findUnique(args: any): Promise<any>;
  };
  projectMember: {
    findFirst(args: any): Promise<any>;
    findMany(args: any): Promise<any[]>;
    create(args: any): Promise<any>;
    update(args: any): Promise<any>;
    deleteMany(args: any): Promise<{ count: number }>;
  };
  user: {
    findUnique(args: any): Promise<any>;
  };
}
