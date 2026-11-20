/**
 * 设备预设（矩阵）——平板（pad）专项
 *
 * Playwright 自带的 devices 里没有 Pixel Tablet，平板矩阵又需要统一口径，
 * 所以这里维护一份显式预设：viewport / deviceScaleFactor / isMobile / hasTouch / userAgent。
 * iPad Pro 11、iPad Mini、Galaxy Tab S9 的取值与 Playwright 自带描述符一致；
 * Pixel Tablet 由本文件定义（Playwright 1.65 尚未收录）。
 *
 * 生成器（server.ts 的 defaultConfig）按 MATRIX_DEVICES 里的名字渲染 projects：
 * - 命中 PAD_PRESETS：直接展开成本文件的预设（不依赖 Playwright 是否有该设备）；
 * - 其他名字：沿用 `...devices['名称']`（iPhone/Pixel 手机预设）。
 */

export interface DeviceUse {
  viewport: { width: number; height: number };
  deviceScaleFactor: number;
  isMobile: boolean;
  hasTouch: boolean;
  userAgent?: string;
}

export interface PadPreset extends DeviceUse {
  name: string;
  /** 该设备在真实世界默认的浏览器内核（仅作说明；矩阵里设备项目统一跑 chromium）。 */
  browserType: 'chromium' | 'webkit';
}

const IPAD_UA = 'Mozilla/5.0 (iPad; CPU OS 12_2 like Mac OS X) AppleWebKit/605.1.15 '
  + '(KHTML, like Gecko) Version/27.2 Mobile/15E148 Safari/604.1';
const GALAXY_TAB_UA = 'Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 '
  + '(KHTML, like Gecko) Chrome/158.0.8127.18 Safari/537.36';
const PIXEL_TABLET_UA = 'Mozilla/5.0 (Linux; Android 14; Pixel Tablet) AppleWebKit/537.36 '
  + '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36';

export const PAD_PRESETS: Record<string, PadPreset> = {
  'iPad Pro 11': {
    name: 'iPad Pro 11',
    viewport: { width: 834, height: 1194 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    userAgent: IPAD_UA,
    browserType: 'webkit',
  },
  'iPad Mini': {
    name: 'iPad Mini',
    viewport: { width: 768, height: 1024 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    userAgent: IPAD_UA,
    browserType: 'webkit',
  },
  'Galaxy Tab S9': {
    name: 'Galaxy Tab S9',
    viewport: { width: 640, height: 1024 },
    deviceScaleFactor: 2.5,
    isMobile: true,
    hasTouch: true,
    userAgent: GALAXY_TAB_UA,
    browserType: 'chromium',
  },
  'Pixel Tablet': {
    name: 'Pixel Tablet',
    viewport: { width: 800, height: 1280 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
    userAgent: PIXEL_TABLET_UA,
    browserType: 'chromium',
  },
};

export const PAD_DEVICES = Object.keys(PAD_PRESETS);

/** 兼容矩阵允许的设备名：手机沿用 Playwright 内置预设，平板走上表。 */
export const MATRIX_DEVICES = [
  'iPhone 14',
  'iPhone 15',
  'Pixel 7',
  'Pixel 8',
  ...PAD_DEVICES,
];

/** 用例标签 / platform 字段到设备预设的映射：platform:pad 默认 iPad Pro 11。 */
export const PLATFORM_DEVICE: Record<string, string> = {
  pad: 'iPad Pro 11',
  ipad: 'iPad Pro 11',
  tablet: 'iPad Pro 11',
  iphone: 'iPhone 14',
  ios: 'iPhone 14',
  android: 'Pixel 7',
  phone: 'Pixel 7',
};

/** platform 名（pad/ipad/tablet/...）→ 设备名；无映射返回空串。 */
export function deviceForPlatform(platform: string): string {
  const key = (platform || '').trim().toLowerCase();
  return PLATFORM_DEVICE[key] || '';
}

/** 把一组设备名转成 use 对象文本（用于生成 playwright.config.ts）。 */
export function renderDeviceUse(name: string): string {
  const preset = PAD_PRESETS[name];
  if (!preset) {
    return `{ ...devices[${JSON.stringify(name)}] }`;
  }
  const parts = [
    `viewport: { width: ${preset.viewport.width}, height: ${preset.viewport.height} }`,
    `deviceScaleFactor: ${preset.deviceScaleFactor}`,
    `isMobile: ${preset.isMobile}`,
    `hasTouch: ${preset.hasTouch}`,
  ];
  if (preset.userAgent) parts.push(`userAgent: ${JSON.stringify(preset.userAgent)}`);
  return `{ ${parts.join(', ')} }`;
}

/** 生成 projects 里的一行：{ name: '设备名', use: {...} }。 */
export function renderProject(name: string): string {
  return `    { name: ${JSON.stringify(name)}, use: ${renderDeviceUse(name)} },`;
}
