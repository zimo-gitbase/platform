/**
 * insights 域用到的 Prisma 委托子集（结构化接口）。
 * 目的：service 只依赖这几个方法，校验脚本可注入 fake 而不需要数据库。
 * 参数/返回值保持宽松（any），与 Prisma 生成的类型结构兼容。
 */
export interface InsightsDb {
  project: {
    findUnique(args: any): Promise<any>;
  };
  /** 能力自评的数据源：Django ProjectKnowledge 最新快照（Nest 侧 projectId unique）。 */
  projectKnowledge: {
    findUnique(args: any): Promise<any>;
  };
  defect: {
    findMany(args: any): Promise<any[]>;
  };
  caseDefectLink: {
    findMany(args: any): Promise<any[]>;
  };
  testCase: {
    count(args: any): Promise<number>;
    findMany(args: any): Promise<any[]>;
  };
  testCaseVersion: {
    findMany(args: any): Promise<any[]>;
  };
  testCodeArtifact: {
    findMany(args: any): Promise<any[]>;
  };
  codeVersion: {
    findMany(args: any): Promise<any[]>;
  };
  executionResult: {
    count(args: any): Promise<number>;
    findMany(args: any): Promise<any[]>;
  };
  requirement: {
    count(args: any): Promise<number>;
  };
  requirementCaseLink: {
    findMany(args: any): Promise<any[]>;
  };
  iteration: {
    findMany(args: any): Promise<any[]>;
  };
  testPlan: {
    findMany(args: any): Promise<any[]>;
  };
  securityRun: {
    findFirst(args: any): Promise<any>;
  };
}
