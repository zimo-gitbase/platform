import JSZip from 'jszip';
import pdfParse from 'pdf-parse';

/**
 * 需求文档文件解析（与 Django apps/requirements_mgmt/fileparse.py 对等）：
 * txt/md 直读，docx 解 zip 读 word/document.xml 按 <w:p>/<w:t> 正则抽段落，
 * pdf 用 pdf-parse 抽文本（Django 侧为 pypdf，抽取结果的分页拼接格式可能略有差异）。
 */

/** 对应 Django 视图层捕获的 (ValueError, RuntimeError, KeyError)：转成「文件解析失败：…」。 */
export class FileParseError extends Error {}

export async function extractDocx(data: Buffer): Promise<string> {
  // 坏 zip 在此抛错——与 Django zipfile.BadZipFile 未被视图捕获、走 500 的行为一致。
  const zip = await JSZip.loadAsync(data);
  const entry = zip.file('word/document.xml');
  if (!entry) {
    // 对应 Django zf.read 的 KeyError（str(KeyError) 带引号）
    throw new FileParseError("'word/document.xml'");
  }
  const xml = await entry.async('string');
  const paragraphs: string[] = [];
  const paras = xml.match(/<w:p[ >][\s\S]*?<\/w:p>/g) || [];
  for (const para of paras) {
    const texts = [...para.matchAll(/<w:t[^>]*>([^<]*)<\/w:t>/g)].map((m) => m[1]);
    if (texts.length) paragraphs.push(texts.join(''));
  }
  return paragraphs.join('\n');
}

export async function extractPdf(data: Buffer): Promise<string> {
  const result = await pdfParse(data);
  return result.text;
}

export async function extractText(filename: string, data: Buffer): Promise<string> {
  const name = (filename || '').toLowerCase();
  if (name.endsWith('.docx')) return extractDocx(data);
  if (name.endsWith('.pdf')) return extractPdf(data);
  // Django 为 decode('utf-8', errors='ignore')；TextDecoder 对非法字节以 U+FFFD 替换而非丢弃（微小差异）。
  return new TextDecoder('utf-8').decode(data);
}
