import copy
import json
from pathlib import Path
import pytest
from aiforstudy.core.exam_analysis import analyze, select, validate_annotations, load_annotations
from aiforstudy.core.course_library import load_library
ROOT=Path(__file__).resolve().parents[1]





def test_reference_calculations():
 s=pytest.importorskip("sympy")
 p,x,y,a,b,c,d,z=s.symbols('p x y a b c d z')
 u=a*x**3+b*x*x*y+c*x*y*y+d*y**3
 assert s.expand(s.diff(u,x,2)+s.diff(u,y,2)-(6*a+2*c)*x-(2*b+6*d)*y)==0
 assert s.simplify(1/(2*p)-1/(p-1)+1/(2*(p-2))-1/(p*(p-1)*(p-2)))==0
 assert s.residue(s.cos(z)/(z-s.I),z,s.I)==s.cosh(1)
 assert s.series(1/(1-z)+s.exp(z),z,0,6).removeO()==sum((1+1/s.factorial(n))*z**n for n in range(6))




def test_analysis_edit_invalidates_only_declared_reader_consumers(tmp_path,monkeypatch):
 from aiforstudy.pipeline.runner import Runner
 from aiforstudy.pipeline import stage_io
 from aiforstudy.core.digest import digest_of
 from support.runtime_tree import copy_runtime
 package,adapters=tmp_path/'package',tmp_path/'adapters'
 copy_runtime(package,adapters)
 runner=object.__new__(Runner)
 monkeypatch.setattr(runner,'_runtime_package_root',lambda:package)
 monkeypatch.setattr(stage_io,'_repo_root',lambda:adapters)
 monkeypatch.setattr(runner,'_runtime_identity',lambda:{'python':{},'dependencies':{}})
 before={s:runner._stage_runtime_identity(s) for s in ['render','delivery','lesson']}
 p=package/'core/exam_analysis.py'
 p.write_text(p.read_text().replace("'recency_decay': 0.75", "'recency_decay': 0.5"))
 after={s:runner._stage_runtime_identity(s) for s in before}
 for stage in ['render','delivery']:
  assert digest_of(after[stage])!=digest_of(before[stage])
  assert {k for k,v in before[stage]['package'].items() if after[stage]['package'][k]!=v}=={'core/exam_analysis.py'}
 assert after['lesson']==before['lesson']
