"""Build the two authored sample chapters used by the local site UX check."""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

# A script invocation puts server/scripts on sys.path; the shared renderer lives at the repo root.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from blocks.render.build import write_reader_site


PROJECTION_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="760" height="220"
  viewBox="0 0 760 220" role="img" aria-labelledby="title description">
  <title id="title">向量在横轴上的正交投影</title>
  <desc id="description">从原点到坐标（4，2）的箭头沿垂直方向投影在横轴上。垂足的坐标是（4，0）。</desc>
  <defs>
    <pattern id="grid" x="84" y="174" width="54" height="54" patternUnits="userSpaceOnUse">
      <path d="M0 54V0H54" fill="none" stroke="#cbd9cd" stroke-width="1"/>
    </pattern>
  </defs>
  <rect width="760" height="220" rx="9" fill="#f2f5ed"/>
  <rect x="30" y="18" width="402" height="172" fill="url(#grid)"/>
  <g stroke="#829483" fill="none" stroke-width="1.4">
    <path d="M30 174H436m-6-3 6 3-6 3M84 190V15m-3 6 3-6 3 6"/>
    <path d="M300 66v108" stroke="#68836e" stroke-dasharray="5 5"/>
    <path d="M288 174v-12h12"/>
  </g>
  <path d="M84 174 300 66" stroke="#23634d" stroke-width="4" stroke-linecap="round"/>
  <path d="m300 66-15 2 5 10z" fill="#23634d"/>
  <path d="M84 174h215" stroke="#a46738" stroke-width="4" stroke-linecap="round"/>
  <circle cx="300" cy="174" r="4.2" fill="#a46738"/>
  <g font-family="Georgia,serif" font-size="19" fill="#485c4e">
    <text x="62" y="196" font-style="italic">O</text><text x="443" y="179" font-style="italic">x</text>
    <text x="63" y="24" font-style="italic">y</text><text x="309" y="64" fill="#185b45">v = (4, 2)</text>
    <text x="282" y="201" fill="#8c522b">(4, 0)</text>
  </g>
  <path d="M477 29v162" stroke="#ccd6c9"/>
  <g font-family="'Noto Sans CJK SC','Microsoft YaHei',sans-serif" font-size="16" fill="#334d3c">
    <path d="M505 58h28" stroke="#23634d" stroke-width="4"/><text x="545" y="64">原向量</text>
    <path d="M505 110h28" stroke="#a46738" stroke-width="4"/><text x="545" y="116">沿横轴的投影</text>
    <path d="M505 162h28" stroke="#68836e" stroke-width="2" stroke-dasharray="5 4"/><text x="545" y="168">垂直方向的余量</text>
  </g>
</svg>
"""


def write_chapter(destination: Path, chapter_id: str, chapter_title: str, title: str, body: str,
                  *, projection: bool = False) -> None:
    unit_id = chapter_id + "-S01"
    blocks = [
        {"group": name, "block_id": f"{unit_id}-{name}", "json_pointer": "/" + name, "owner_id": unit_id,
         "anchor": f"reader-{unit_id}-{name}", "markdown": text, "raw_text": text, "visible_text": text,
         "field_label": label, "collapsed": False}
        for name, text, label in (("title", title, "标题"), ("body_markdown", body, "正文"))
    ]
    unit = {"title": title, "reader_document": {
        "schema_version": "ReaderDocumentV1", "unit_id": unit_id, "blocks": blocks,
    }}
    figures = {}
    if projection:
        figures["projection"] = {"file": "projection.svg", "alt_text": "向量和它在横轴上的投影"}
        unit["reader_media"] = [{"request_id": "projection", "kind": "figure", "figure_id": "projection"}]
        # The introductory paragraph is the first syntax block of this Markdown field.
        mount = {"mount_id": "projection-mount", "anchor_id": "projection-anchor",
                 "target_pointer": "/body_markdown", "resolved_block_id": blocks[1]["block_id"] + ":0",
                 "edge": "after", "order_at_anchor": 0, "source_id": "projection",
                 "source_kind": "media", "unit_id": unit_id, "owner_id": unit_id,
                 "source_hash": "sha256:" + hashlib.sha256(PROJECTION_SVG.encode()).hexdigest()}
        unit["reader_layout"] = {"schema_version": "ReaderLayoutV1", "mounts": [mount]}

    data = {"book": "linear-algebra", "scope": [unit_id], "units": {unit_id: unit}, "concepts": {},
            "figures": figures, "tree": [{"id": chapter_id, "title": chapter_title,
                                        "children": [{"id": unit_id, "title": title, "unit": True}]}]}
    folder = destination / chapter_id
    write_reader_site(data, folder, book="线性代数讲义")
    if projection:
        (folder / "projection.svg").write_text(PROJECTION_SVG, encoding="utf-8")


def build(destination: Path) -> None:
    write_chapter(destination, "CH01", "向量与几何", "把向量投影到一条直线", r"""从原点出发，沿向量 $v=(4,2)$ 走到箭头的尖端。再从尖端向横轴作垂线，看看垂足落在哪里。

横坐标仍是 $4$，纵坐标变成了 $0$。从原点指向垂足的向量 $(4,0)$，就是原向量在横轴上的正交投影。留下的余量 $(0,2)$ 与横轴垂直。

## 换一个观察方向

沿直线取一个单位向量 $u$。点积 $v\cdot u$ 给出沿这个方向的有符号长度，乘以 $u$ 就得到投影向量：

$$\operatorname{proj}_{u}(v)=(v\cdot u)u.$$

取 $u=(1,0)$ 代入，点积等于 $4$，投影是 $4(1,0)=(4,0)$，与图中的垂足一致。""", projection=True)

    write_chapter(destination, "CH02", "矩阵与变换", "矩阵怎样改变面积", r"""在平面上画一个单位正方形。把每个点的横坐标变成原来的两倍，纵坐标保持原值。新图形宽 $2$、高 $1$，面积变成了原来的两倍。

## 从两条边读出矩阵

原点保持在原处，两条单位边分别变成 $(2,0)$ 和 $(0,1)$。把变换后的两个向量按列排列，就得到这个线性变换的矩阵：

$$A=\begin{pmatrix}2&0\\0&1\end{pmatrix},\qquad \det A=2.$$

对于一般的二维线性变换，单位正方形变成平行四边形，其面积是行列式的绝对值。行列式为负时，图形的定向发生了翻转。

## 试一次翻转

把横坐标变成原来的 $-2$ 倍，纵坐标仍然保持原值。观察从原点出发的两条边，想一想哪些长度变了，以及它们的定向发生了什么变化。""")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination)
