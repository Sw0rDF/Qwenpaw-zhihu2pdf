#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
知乎内容 → PDF 整合版（三合一）
================================
整合三种方案:
  1. API 优先 (cn-scraper cookie + weasyprint) — 快
  2. Playwright 浏览器兜底 (Chrome 渲染 + 打印) — 稳
  3. 双输出: PDF + HTML

用法:
  python zhihu2pdf_v2.py <answer_id|article_id|URL> [输出.pdf]

示例:
  python zhihu2pdf_v2.py 482153928
  python zhihu2pdf_v2.py 2061396311329584267 ~/Desktop/文章.pdf
  python zhihu2pdf_v2.py https://zhuanlan.zhihu.com/p/482153928

依赖: weasyprint, playwright(可选,用于兜底), cn-scraper cookie
"""
import sys
import os
import re
import json
import time
import shutil
import urllib.request
from datetime import datetime

# ============ 配置 ============
COOKIE_PATH = os.path.expanduser('~/.cn-scraper-cookies/zhihu.json')
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
OUT_DIR = os.path.join(os.getcwd(), 'zhihu_outputs')


# ============ 工具函数 ============
def load_cookies():
    """加载知乎 Cookie"""
    if not os.path.exists(COOKIE_PATH):
        return {}
    with open(COOKIE_PATH, encoding='utf-8') as f:
        return json.load(f)


def cookie_str():
    c = load_cookies()
    return '; '.join(f'{k}={v}' for k, v in c.items())


def parse_input(text):
    """解析输入: answer_id / article_id / URL"""
    text = text.strip()
    if text.startswith('http'):
        m = re.search(r'/answer/(\d+)', text)
        if m:
            return 'answer', m.group(1)
        m = re.search(r'/p/(\d+)', text)
        if m:
            return 'article', m.group(1)
        raise ValueError(f'无法从 URL 解析: {text}')
    if text.isdigit():
        return 'answer', text
    raise ValueError(f'无效输入: {text}')


def fetch_by_api(kind, vid):
    """方式1: API 抓取 (回答/文章)"""
    if kind == 'answer':
        url = f'https://www.zhihu.com/api/v4/answers/{vid}?include=content,voting,comment_count'
        referer = 'https://www.zhihu.com/'
    else:
        url = f'https://www.zhihu.com/api/v4/articles/{vid}?include=content,voteup_count,comment_count'
        referer = f'https://zhuanlan.zhihu.com/p/{vid}'

    req = urllib.request.Request(url, headers={
        'User-Agent': UA, 'Referer': referer, 'Cookie': cookie_str(),
    })
    resp = urllib.request.urlopen(req, timeout=30)
    data = json.loads(resp.read().decode())
    return data


def extract_images(content, max_count=80):
    """提取图片 URL (多格式兼容)"""
    patterns = [
        r'data-original="(https://[^"]+zhimg\.com/[^"]+)',
        r'data-actualsrc="(https://[^"]+zhimg\.com/[^"]+)',
        r'<img[^>]+src="(https://[^"]+zhimg\.com/[^"]+)',
        r'(https://(?:pica|pic1|picx|pic2|pic3)\.zhimg\.com/[^\s"\'<>]+)',
    ]
    urls = []
    for p in patterns:
        urls += re.findall(p, content)
    # 去掉大小后缀 (?xxx)
    cleaned = []
    for u in urls:
        u = u.split('?')[0]
        if u not in cleaned:
            cleaned.append(u)
    return cleaned[:max_count]


def download_images(img_urls, out_dir):
    """下载图片到本地"""
    os.makedirs(out_dir, exist_ok=True)
    ok = 0
    for i, u in enumerate(img_urls):
        try:
            req = urllib.request.Request(u, headers={'User-Agent': UA, 'Referer': 'https://www.zhihu.com/'})
            data = urllib.request.urlopen(req, timeout=30).read()
            ext = 'jpg' if data[:3] == b'\xff\xd8\xff' or b'JFIF' in data[:512] else 'png'
            fname = f'{i+1:03d}.{ext}'
            with open(os.path.join(out_dir, fname), 'wb') as f:
                f.write(data)
            ok += 1
            # 替换 HTML 中的图片 URL
            global API_HTML
            API_HTML = API_HTML.replace(u, f'file://{out_dir}/{fname}')
        except Exception as e:
            print(f'  [x] 图片 {i+1} 下载失败: {e}')
        time.sleep(0.12)
    return ok


def clean_content(html):
    """清洗知乎 RTE HTML:
    1. 去掉 noscript 包装, 保留其中真实图片 <img>
    2. 删除 lazy 占位 SVG (src 为 data:image/svg+xml 的 img)
    3. 保留正常图片
    """
    def unnoscript(m):
        return m.group(1)
    html = re.sub(r'<noscript>(<img[^>]*>)</noscript>', unnoscript, html, flags=re.S)
    # 删除 lazy 占位 (src=data:image/svg+xml)
    html = re.sub(r'<img[^>]*src="data:image/svg\+xml[^"]*"[^>]*>', '', html, flags=re.S)
    return html


def api_to_html(data, kind):
    """API 数据 → HTML"""
    if kind == 'answer':
        title = '知乎回答'
        author = data.get('author', {}).get('name', '匿名')
        voteup = data.get('voteup_count', 0)
        content = data.get('content', '')
        q = data.get('question', {})
        if q:
            title = q.get('title', '知乎回答')
    else:
        title = data.get('title', '知乎专栏文章')
        author = data.get('author', {}).get('name', '匿名')
        voteup = data.get('voteup_count', 0)
        content = data.get('content', '')
    return title, author, voteup, content


# ============ 浏览器兜底 ============
def fetch_by_playwright(url, output_pdf):
    """方式2: Playwright 浏览器渲染 + Chrome 打印 PDF"""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print('[!] Playwright 未安装，尝试 pip install playwright && playwright install chromium')
        return False

    import asyncio

    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=['--no-sandbox', '--disable-blink-features=AutomationControlled'],
            )
            ctx = await browser.new_context(
                user_agent=UA,
                viewport={'width': 1400, 'height': 1000},
                locale='zh-CN',
            )
            # 注入 cookie
            for k, v in load_cookies().items():
                try:
                    await ctx.add_cookies([{
                        'name': k, 'value': v,
                        'domain': '.zhihu.com', 'path': '/',
                    }])
                except Exception:
                    pass

            page = await ctx.new_page()
            await page.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
            await page.goto(url, wait_until='domcontentloaded', timeout=45000)

            # 滚动加载所有图片
            await page.evaluate("""
                async () => {
                    await new Promise(r => {
                        let h = 0, d = 200;
                        let t = setInterval(() => {
                            window.scrollBy(0, d);
                            h += d;
                            if (h >= document.body.scrollHeight) { clearInterval(t); r(); }
                        }, 150);
                    });
                }
            """)
            time.sleep(1.5)

            # 移除干扰元素
            await page.evaluate("""
                () => {
                    const sels = [
                        '.ColumnPageHeader', '.Comments-container',
                        '.Recommendations-Main', '.Sticky', '.CornerButtons',
                        'div[style*="transform-origin: center bottom"]',
                        '.QuestionHeader-side', '.Question-sideColumn'
                    ];
                    sels.forEach(sel => {
                        document.querySelectorAll(sel).forEach(e => e.remove());
                    });
                }
            """)

            await page.emulate_media_type('screen')
            await page.pdf(
                path=output_pdf,
                format='A4', margin={'top': '15mm', 'bottom': '15mm', 'left': '15mm', 'right': '15mm'},
                print_background=True,
            )
            await browser.close()
        return True

    try:
        return asyncio.run(_run())
    except Exception as e:
        print(f'[!] Playwright 兜底失败: {e}')
        return False


# ============ 将 API HTML 转 PDF ============
def weasyprint_to_pdf(html_path, pdf_path):
    """方式1: weasyprint HTML → PDF"""
    try:
        from weasyprint import HTML
        HTML(filename=html_path).write_pdf(pdf_path)
        return os.path.exists(pdf_path)
    except ImportError:
        print('[!] weasyprint 未安装: pip install weasyprint')
        return False


# ============ 主流程 ============
def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    raw = sys.argv[1]
    out_arg = sys.argv[2] if len(sys.argv) > 2 else None
    os.makedirs(OUT_DIR, exist_ok=True)

    try:
        kind, vid = parse_input(raw)
    except ValueError as e:
        print(f'[!] {e}')
        sys.exit(1)

    url = f'https://zhuanlan.zhihu.com/p/{vid}' if kind == 'article' else f'https://www.zhihu.com/question/x/answer/{vid}'
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    print(f'=== 处理: {kind} #{vid} ===')

    # ======= 尝试 API =======
    api_ok = False
    try:
        print('[1] 尝试 API 抓取...')
        data = fetch_by_api(kind, vid)
        title, author, voteup, content = api_to_html(data, kind)
        if not content or len(content) < 50:
            raise ValueError('API 内容为空')
        api_ok = True
        print(f'    ✅ API 成功: {title} | 作者 {author} | {len(content)} 字')

        # 提取图片
        global API_HTML
        API_HTML = content
        imgs = extract_images(content)
        print(f'    找到 {len(imgs)} 张图片, 下载中...')
        img_dir = os.path.join(OUT_DIR, f'zhihu_{vid}_imgs')
        downloaded = download_images(imgs, img_dir)
        print(f'    成功下载 {downloaded} 张')

        # 生成 HTML
        API_HTML_CLEAN = clean_content(API_HTML)
        safe_title = re.sub(r'[<>:"/\\|?*\n\r\t]', '_', title)[:40]
        html_path = os.path.join(OUT_DIR, f'知乎_{safe_title}_{ts}.html')
        html_content = f'''<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
body{{font-family:"PingFang SC","Microsoft YaHei",sans-serif;max-width:800px;margin:0 auto;padding:30px;line-height:1.8;color:#16171a;}}
h1{{color:#1677ff;font-size:24px;border-bottom:2px solid #1677ff;padding-bottom:10px;}}
.meta{{color:#888;font-size:14px;margin:10px 0 20px;padding-bottom:10px;border-bottom:1px solid #eee;}}
p{{margin:12px 0;text-align:justify;}}
p:empty, p.ztext-empty-paragraph{{display:none;}}
blockquote{{border-left:4px solid #1677ff;padding-left:16px;margin:16px 0;color:#646669;}}
img{{max-width:100%;max-height:240mm;width:auto;height:auto;object-fit:contain;display:block;margin:12px auto;border-radius:8px;break-inside:avoid;}}
strong{{color:#000;}}
</style></head><body>
<h1 style="page-break-after:avoid;">{title}</h1>
<div class="meta">知乎 · 作者: {author} · 点赞: {voteup} · 来源: API</div>
{API_HTML_CLEAN}
</body></html>'''
        with open(html_path, 'w', encoding='utf-8') as f:
            f.write(html_content)
        print(f'    HTML: {html_path}')

        # 输出路径
        if out_arg:
            pdf_path = out_arg
        else:
            pdf_path = os.path.join(OUT_DIR, f'知乎_{safe_title}_{ts}.pdf')

        print('[2] weasyprint 转 PDF...')
        if weasyprint_to_pdf(html_path, pdf_path):
            print(f'    ✅ PDF: {pdf_path} ({os.path.getsize(pdf_path)//1024} KB)')
            sys.exit(0)
        else:
            print('    ⚠️ weasyprint 失败, 尝试浏览器兜底...')
    except Exception as e:
        print(f'    [x] API 失败: {e}')

    # ======= 浏览器兜底 =======
    print('[3] Playwright 浏览器兜底...')
    if out_arg:
        pdf_path = out_arg
    else:
        pdf_path = os.path.join(OUT_DIR, f'zhihu_{kind}_{vid}_{ts}.pdf')

    # 构造真实 URL
    real_url = f'https://zhuanlan.zhihu.com/p/{vid}' if kind == 'article' else f'https://www.zhihu.com/question/{vid}/answer/{vid}'
    if kind == 'answer':
        # 通过 API 拿 question id
        try:
            data = fetch_by_api('answer', vid)
            qid = data.get('question', {}).get('id')
            if qid:
                real_url = f'https://www.zhihu.com/question/{qid}/answer/{vid}'
        except Exception:
            pass

    if fetch_by_playwright(real_url, pdf_path):
        print(f'    ✅ PDF (浏览器): {pdf_path} ({os.path.getsize(pdf_path)//1024} KB)')
        sys.exit(0)
    else:
        print('[x] 全部方案失败')
        sys.exit(1)


if __name__ == '__main__':
    main()