# zhihu2pdf

知乎回答 / 文章 → PDF 的自动化转换工具。支持 78 张图片全部提取，排版整洁，无空白页。

## 功能

- **API 优先**：直接调知乎 v4 API + weasyprint 渲染，速度快
- **浏览器兜底**：API 失败时自动切到 Playwright + Chrome 渲染
- **双输出**：PDF + HTML 同时生成
- **图片完整**：全部本地化，离线可读
- **排版优化**：空段落折叠、图片自适应高度、无孤行断页

## 安装依赖

```bash
pip install weasyprint playwright
playwright install chromium
```

## 使用方式

```bash
# 知乎回答
python zhihu2pdf.py 482153928

# 知乎专栏文章
python zhihu2pdf.py 2061396311329584267

# 完整 URL
python zhihu2pdf.py https://zhuanlan.zhihu.com/p/482153928

# 指定输出路径
python zhihu2pdf.py 482153928 ~/Desktop/文章.pdf
```

## 配置

将知乎 Cookie 存入：

```
~/.cn-scraper-cookies/zhihu.json
```

格式示例：

```json
{
  "z_c0": "your_z_c0_value",
  "d_c0": "your_d_c0_value"
}
```

## 输出

默认生成到当前目录 `zhihu_outputs/` 下：

- `知乎_标题_时间戳.html` — 中间 HTML
- `知乎_标题_时间戳.pdf` — 最终 PDF
- `zhihu_XXX_imgs/` — 图片缓存目录

## 排版处理

- `noscript` 包裹的重复图片 → 只保留一个
- `data:image/svg+xml` lazy 占位 → 自动删除
- 空段落（`<p><br/></p>`）→ `display:none`，不参与布局
- 图片 `max-height:240mm` 自适应，避免强制换页
- `orphans/widows` 不设限制，单行段落不产生孤立页

## License

MIT