"""Role instructions around one frozen policy and the actual strict V4 schema."""
from __future__ import annotations
import json
from .content_contracts import LessonContentV4, ContentAuthoringV1, LearningCheckV1, as_dict
from .source_context import PROFILE_GUIDANCE_FIELDS
from .content_policy import (READER_SUPPORT_RULES,
    THEOREM_INDEX_RULES, CONVENTION_RULES, REVIEW_STABILITY_RULES)
from ...errors import ContractError
from ...core.prompt_assets import load_prompt_asset


def content_schema_example():
    """A minimal complete convention, validated by the same model as production."""
    value={
        '_meta':{'schema_version':'4.0','file_type':'LessonContentV4'},
        'unit_id':'EXAMPLE-UNIT','title':'记号约定',
        'reader_intro':'读完后能判断零是否属于本节 n 的取值范围。',
        'prerequisite_recaps':[],
        'body_markdown':'本节用 n 表示非负整数，包括零。例如 n=0 和 n=2 都符合约定，n=-1 不符合。请判断 n=0 是否允许，并用本节约定说明理由。',
        'summary':'这里的 n 可以为零，但不能为负数。',
        'annotations':[], 'explainables':[], 'examples':[], 'concepts':[],
        'teaching_plan':{
            'goals':[{'id':'G-CONVENTION','observable_task':'判断给定整数是否可作为 n','claim_refs':['K-CONVENTION'],'level':'core'}],
            'prerequisites':[],
            'claims':[{'id':'K-CONVENTION','kind':'convention','source_refs':[{'kind':'textbook','obligation_id':'SO-CONVENTION','quote':'本节用 n 表示非负整数，包括零。'}], 'conditions':['n 是非负整数'],'conclusion':'n 可以取零','symbols':['n']}]},
        'teaching_evidence':[{'goal_id':'G-CONVENTION','purpose':'definition','reader_pointer':'/body_markdown','claim_refs':['K-CONVENTION']},{'goal_id':'G-CONVENTION','purpose':'understanding_check','reader_pointer':'/body_markdown','claim_refs':['K-CONVENTION']}],
        'math_models':[], 'learning_checks':[],
    }
    return LessonContentV4.model_validate(value).model_dump(mode='json',by_alias=True,exclude_defaults=True)


def reader_presentation_example():
    """Contract-valid, self-contained convention; no invented frozen source IDs."""
    content = content_schema_example()
    main = '### 约定与边界\n\n零也算吗？本节约定 $n$ 表示非负整数，也就是不小于零的整数，所以边界 $n=0$ 允许取到。'
    proof = '### 证明：零符合约定\n\n零是整数且 $0\\ge 0$，满足非负整数定义。证毕。'
    worked = '### 例题：判断取值\n\n$n=2$ 与 $n=-1$ 都是整数；$2>0$ 符合，$-1<0$ 不符合。'
    takeaway = '### 方法回顾\n\n先查是否整数，再查是否 $\\ge 0$，别把非负当成严格为正。'
    content['body_markdown'] = '\n\n'.join((main, proof, worked, takeaway))
    content['teaching_plan']['claims'][0]['source_refs'] = []
    content['teaching_evidence'] = [
        {'goal_id': 'G-CONVENTION', 'purpose': purpose,
         'reader_pointer': '/body_markdown', 'claim_refs': ['K-CONVENTION'],
         'quote': quote, 'reader_role': role}
        for purpose, quote, role in [('definition', main, 'main'),
            ('derivation', proof, 'proof'), ('example', worked, 'worked_example'),
            ('contrast', takeaway, 'main')]]
    return LessonContentV4.model_validate(content).model_dump(mode='json', by_alias=True, exclude_defaults=True)



def authoring_schema_example():
    content=content_schema_example()
    return ContentAuthoringV1.model_validate({'schema_version':'ContentAuthoringV1','content':content,
        'media_requirements':{'schema_version':'AuthorMediaRequirementsV1','requests':[],
        'decisions':[{'goal_id':'G-CONVENTION','target_id':'G-CONVENTION','requirement':'none',
        'reason':'直接对照非负定义即可判断零。','benefit':'明确零是允许的边界。','cost':'图示会增加无须使用的坐标约定。',
        'text_alternative':'正文已有零与负数的正反例和可见判断任务。','request_ids':[],'handled_by':'media'}]}}).model_dump(mode='json',by_alias=True,exclude_defaults=True)


def learning_check_examples():
    base={'id':'CHECK-CONVENTION','kind':'boolean','source_kind':'derived','goal_refs':['G-CONVENTION'],
        'source_refs':[],'statement':'本节允许 n=0。','input_spec':{'options':[]},
        'scoring':{'accepted_inputs':[True]},'hints':['检查非负是否包含零。'],'answer':'允许，零属于非负整数。',
        'misconception_feedback':[{'id':'M-ZERO','inputs':[False],'feedback':'非负包含零，正数才排除零。'}],
        'test_cases':[{'id':'T-YES','input':True,'expected':'correct','coverage':'correct'},
            {'id':'T-NO','input':False,'expected':'incorrect','coverage':'wrong'},
            {'id':'T-BOUND','input':'true','expected':'invalid','coverage':'boundary'}]}
    return [LearningCheckV1.model_validate(base).as_dict()]


def balanced_authoring_example():
    """Concise positive exemplar: ### short beats + concrete example -> general promotion."""
    return {'content': {
        'title':'乘积转置反序律（仅演示写法与组织，勿照抄）',
        'body_markdown':(
            '### 为什么要反转顺序？\n\n'
            r'先拿具体小矩阵试：取 $A=(1\ 2)$、$B=(3\ 4)^T$，乘积 $AB=(11)$ 转置仍是 $(11)$；'
            r'不反序写 $A^TB^T$ 连维数都不匹配，反序写 $B^TA^T=(3\ 4)(1\ 2)^T=(11)$ 才行得通。'
            '\n\n### 原位推广到一般矩阵\n\n'
            r'把上面的 $(1,2)$ 换成一般 $(i,j)$ 元即得 $(AB)^T=B^TA^T$（详解见[[EXPLAIN:DEMO-TRANSPOSE|乘积转置反序律]]，'
            '避坑见[[NOTE:DEMO-ORDER-PITFALL|别漏掉反序]]）。'
            '\n\n观察下图行列配对的对调，再看[[EXAMPLE:DEMO-EXAMPLE|小矩阵验算]]。'),
        'explainables':[{'id':'DEMO-TRANSPOSE', 'name':'乘积转置反序律',
            'what':r'$A$ 为 $m\times k$、$B$ 为 $k\times n$ 矩阵时，$(AB)^T=B^TA^T$。',
            'why':'转置交换行号与列号，把“行×列”的配对顺序整体反转。'}],
        'annotations':[{'id':'DEMO-ORDER-PITFALL', 'kind':'pitfall', 'title':'别漏掉反序',
            'markdown':r'一般 $(AB)^T\ne A^TB^T$，即便都是方阵也须先换序再各自转置。'}],
        'examples':[{'id':'DEMO-EXAMPLE', 'label':'小矩阵验算',
            'statement':r'设 $A=(1\ 2)$、$B=(3\ 4)^T$，核对 $(AB)^T$ 与 $B^TA^T$。',
            'approach':'分别按先乘后转置与反序转置相乘计算。',
            'steps':[{'id':'DEMO-STEP', 'markdown':r'$AB=(11)\Rightarrow(AB)^T=(11)$，$B^TA^T=(3\ 4)(1\ 2)^T=(11)$。',
                'basis':'矩阵乘法与转置定义。'}],
            'conclusion':'两路结果相同，验证反序律。'}],
        'learning_checks':[{'id':'DEMO-CHECK', 'kind':'boolean', 'source_kind':'derived',
            'statement':r'若 $A$ 为 $2\times 3$、$B$ 为 $3\times 4$，则 $A^TB^T$ 无定义，须反序写成 $B^TA^T$。',
            'input_spec':{'options':[]}, 'scoring':{'accepted_inputs':[True]},
            'answer':r'对，$A^T$ 是 $3\times 2$、$B^T$ 是 $4\times 3$，内维不等。',
            'goal_refs':[], 'source_refs':[], 'hints':['比较 $A^T$ 与 $B^T$ 的维数。'],
            'misconception_feedback':[], 'test_cases':[]}],
    }, 'media_requirements':{'requests':[{
        'request_key':'DEMO-TRANSPOSE-PAIR', 'kind':'image',
        'learning_goal':'直观看到转置把行列配对方向反转。',
        'mathematical_objects':r'$A=(1\ 2)$、$B=(3\ 4)^T$ 与 $B^T,A^T$。',
        'observe':'对比左侧 $AB$ 与右侧 $B^TA^T$ 的行列配对，确认乘积项相同。',
        'caption':'转置同步翻转行列与乘法顺序。', 'alt_text':'对比 AB 与 B^T A^T 配对示意。',
        'placement':{'target_pointer':'/body_markdown',
            'anchor_text':'观察下图行列配对的对调，再看[[EXAMPLE:DEMO-EXAMPLE|小矩阵验算]]。', 'position':'after'},
    }], 'decisions':[{'target_id':'DEMO-TRANSPOSE', 'requirement':'recommended',
        'reason':'用左右静态对比展示同一具体算例的行列配对反转。',
        'request_ids':['DEMO-TRANSPOSE-PAIR']}]}}


def balanced_animation_example():
    """A teaching example, not an animation quota or a new output contract."""
    return {
        'purpose':'仅演示动画与讲解对应，勿照搬。',
        'content':{'title':'复数和的模平方（示例）',
            'reader_intro':'理解交叉项为何合成两倍实部。',
            'body_markdown':('### 把模平方写成与共轭相乘\n\n'
                '> **概念·共轭复数**\n'
                r'> 虚数单位 $i^2=-1$；对 $z=x+iy$（$x,y\in\mathbb{R}$），$\bar z=x-iy$ 为共轭复数。'
                '\n\n把模平方转成自身与共轭相乘，即可用分配律追踪交叉项：'
                r'对 $v=a+ib$，$v\bar v=(a+ib)(a-ib)=a^2+b^2=|v|^2$。'
                '见[[EXPLAIN:DEMO-MOD-SQUARE|乘积形式]]与[[EXAMPLE:DEMO-CROSS-TERMS|一般推导]]。'
                '\n\n### 为何两交叉项合成两倍实部？\n\n'
                '先看[[NOTE:DEMO-CONJ-INTUITION|共轭对称]]，再看动画跟踪虚部抵消。'),
            'explainables':[{'id':'DEMO-MOD-SQUARE', 'name':'模平方与共轭',
                'what':'把模平方写成自己与共轭的乘积。',
                'why':'化为乘积后可直接用分配律追踪交叉项。'}],
            'annotations':[{'id':'DEMO-CONJ-INTUITION', 'kind':'intuition', 'title':'共轭对称与虚部抵消',
                'markdown':r'$w=a+ib$ 与 $\bar w=a-ib$ 对应 $(a,b)$ 与 $(a,-b)$，相加时虚部抵消得 $2a=2\operatorname{Re}w$。'},
                {'id':'DEMO-CONJ-PITFALL', 'kind':'pitfall', 'title':'共轭项通常不是相同项',
                 'markdown':r'不能写成 $2w$：例如 $w=1+i$ 时 $w+\bar w=2$，而 $2w=2+2i$；仅当 $w$ 为实数时才相等。'}],
            'examples':[{'id':'DEMO-CROSS-TERMS', 'label':'模平方和的交叉项',
            'statement':r'设 $z_1,z_2\in\mathbb{C}$，说明 $|z_1+z_2|^2=|z_1|^2+|z_2|^2+2\operatorname{Re}(z_1\bar z_2)$。',
            'approach':'把模平方转成与共轭相乘再用分配律。',
            'steps':[{'id':'EXPAND', 'markdown':r'$|z_1+z_2|^2=(z_1+z_2)(\bar z_1+\bar z_2)=z_1\bar z_1+z_1\bar z_2+z_2\bar z_1+z_2\bar z_2$。',
                       'basis':'共轭保持加法与分配律。'},
                     {'id':'PAIR', 'markdown':r'令 $w=z_1\bar z_2$，则 $\bar w=\bar z_1z_2=z_2\bar z_1$，两交叉项互为共轭。',
                       'basis':'共轭保持乘法、双重共轭还原与交换律。'},
                     {'id':'COMBINE', 'markdown':r'由 $w+\bar w=2\operatorname{Re}w$，两交叉项合并为 $2\operatorname{Re}(z_1\bar z_2)$；[[NOTE:DEMO-CONJ-PITFALL|为何不是2w]]。',
                       'basis':r'对 $w=a+ib$，$w+\bar w=2a=2\operatorname{Re}w$。'}],
            'conclusion':r'故 $|z_1+z_2|^2=|z_1|^2+|z_2|^2+2\operatorname{Re}(z_1\bar z_2)$。',
            'key_points':['模平方先改写成与共轭相乘再用分配律。', '共轭对相加得两倍实部而非两倍原项。'],
            'pitfalls':['勿套实数完全平方公式；反例见[[NOTE:DEMO-CONJ-PITFALL|为何不是2w]]。']}],
            'learning_checks':[{'id':'DEMO-CONJ-CHECK', 'kind':'boolean', 'source_kind':'derived',
                'statement':r'若 $w$ 的虚部非零，$w+\bar w$ 就不等于 $2w$。',
                'input_spec':{'options':[]}, 'scoring':{'accepted_inputs':[True]},
                'answer':r'对，左边为实数，右边虚部非零。', 'goal_refs':[], 'source_refs':[],
                'hints':[], 'misconception_feedback':[], 'test_cases':[]}]},
        'media_requirements':{'requests':[{
            'request_key':'DEMO-CROSS-TERMS-MOTION', 'kind':'animation',
            'learning_goal':'观察共轭对相加时虚部如何抵消。',
            'mathematical_objects':r'复平面上的 $w=z_1\bar z_2$ 与 $\bar w$。',
            'observe':'固定坐标轴，跟踪两项纵向分量与和的落点。',
            'animation':{
                'initial_state':'在复平面标出示例点 (1,1)。',
                'steps':['将 (1,1) 关于实轴反射到 (1,-1)。',
                         '首尾相接相加，标出虚部抵消、和落在 (2,0)。',
                         '原位换成 (a,b)、(a,-b)，改变 b，和始终留在 (2a,0)。'],
                'key_pauses':['反射后','相加后','一般式出现后'],
                'final_state':'两交叉项之和落在实轴 (2a,0)。'},
            'placement':{'target_pointer':'/examples/0/steps/1/markdown',
                'anchor_text':r'令 $w=z_1\bar z_2$，则 $\bar w=\bar z_1z_2=z_2\bar z_1$，两交叉项互为共轭。', 'position':'after'},
            'caption':'共轭对相加，虚部抵消。',
            'alt_text':'关于实轴对称的两点相加落在实轴上。'}],
            'decisions':[{'target_id':'DEMO-CROSS-TERMS', 'requirement':'recommended',
                'reason':'动态改变虚部，观察和始终留在实轴。',
                'request_ids':['DEMO-CROSS-TERMS-MOTION']}]}}


def theorem_index_example():
    """A local first explanation and the marker a later unit may use."""
    return {
        'purpose': '演示首次定理内嵌与后文复用，后文只用目录真实 ID。',
        'later_unit_example': r'先确认除数非零，再用[[CONCEPT:C-DEMO-COMPLEX-INVERSE|非零复数的倒数]]。',
        'content': {
            'body_markdown': '### 为什么非零复数一定有唯一倒数？\n\n除以复数前须先确认它非零，完整结论与证明见下方定理块。\n\n[[EXPLAIN:DEMO-INVERSE-THEOREM|非零复数的倒数]]',
            'concepts': [{'role': 'introduced', 'name': '非零复数的倒数',
                          'summary': '每个非零复数都有唯一的乘法逆元。'}],
            'explainables': [{'id': 'DEMO-INVERSE-THEOREM', 'kind': 'theorem',
                'name': '非零复数的倒数',
                'what': r'若 $z=x+iy$ 是非零复数（$x,y\in\mathbb{R}$），则有唯一乘法逆元 $z^{-1}=\frac{x-iy}{x^2+y^2}$。',
                'why': '乘以共轭消去虚部，再除以正实数模平方。',
                'markdown': '',
                'steps': [
                    {'id': 'DEMO-INVERSE-POSITIVE',
                     'markdown': r'先试 $1+i$：乘共轭得 $(1+i)(1-i)=2$，除以 $2$ 得 $(1-i)/2$。原位换成 $x+iy$：由 $z\ne0$ 知 $x^2+y^2>0$，故 $w=\frac{x-iy}{x^2+y^2}$ 有定义。',
                     'basis': '非零复数实虚部不同时为零，实数平方非负。'},
                    {'id': 'DEMO-INVERSE-PRODUCT',
                     'markdown': r'展开得 $(x+iy)(x-iy)=x^2+y^2$，故 $zw=wz=1$。',
                     'basis': r'分配律、交换律与 $i^2=-1$。'},
                    {'id': 'DEMO-INVERSE-UNIQUE',
                     'markdown': r'若 $uz=zv=1$，则 $u=u(zv)=(uz)v=v$，逆元唯一。',
                     'basis': '乘法结合律。'}]}],
            'examples': [{'id': 'DEMO-INVERSE-USE', 'kind': 'derived_example',
                'label': '计算一个倒数', 'statement': r'求 $1+i$ 的倒数。',
                'approach': '确认非零后代入倒数公式。',
                'steps': [{'id': 'DEMO-INVERSE-SUBSTITUTE',
                    'markdown': r'$1+i\ne0$，代入 $x=y=1$ 得 $(1+i)^{-1}=\frac{1-i}{2}$。',
                    'basis': '[[EXPLAIN:DEMO-INVERSE-THEOREM|非零复数的倒数]]。'}],
                'conclusion': r'倒数是 $\frac{1-i}{2}$。'}]}}


def math_representation_examples():
    """Executable contract examples, without adding operators or fake objects."""
    from ..math.contracts import parse_math_model
    var = lambda name: {'op':'var', 'name':name}
    mul = lambda a,b: {'op':'mul', 'left':var(a), 'right':var(b)}
    def product(x, y, a, b):
        return [{'op':'sub', 'left':mul(x,a), 'right':mul(y,b)},
                {'op':'add', 'left':mul(x,b), 'right':mul(y,a)}]
    components = dict(schema_version='1.0', model_id='complex-components',
        symbols=[dict(name=n,domain='real',assumptions=[]) for n in ('x','y','a','b')],
        objects=[dict(math_object_id='zw',kind='vector',entries=product('x','y','a','b')),
                 dict(math_object_id='wz',kind='vector',entries=product('a','b','x','y'))],
        conditions=[], claims=[dict(claim_id='K-PRODUCT',kind='identity',math_object_id='zw',
            lhs_object_id='zw',rhs_object_id='wz')],source_refs=['source-obligation-product'])
    abstract = dict(schema_version='1.0',model_id='complex-order-abstract',
        symbols=[dict(name=n,domain='real',assumptions=[]) for n in ('x','y')],
        objects=[dict(math_object_id='complex_coordinates',kind='vector',entries=[var('x'),var('y')])],
        conditions=[],claims=[dict(claim_id='K-NO-COMPLEX-ORDER',kind='abstract',
            math_object_id='complex_coordinates',reason='复数的真实对象以实虚部坐标表示；不存在与域运算相容的全序涉及序公理与全称命题，作为概念说明只核知识正确性，不强制证明，不能由坐标代入宣称计算证明。')],
        source_refs=['source-obligation-order'])
    # Check the proposed quotient by multiplying back, using real components.
    # N and D below are Python aliases only; the JSON AST inlines their values.
    const = lambda value: {'op':'const', 'value':value}
    binary = lambda op,left,right: {'op':op, 'left':left, 'right':right}
    square = lambda base: {'op':'pow', 'base':base, 'exponent':2}
    x, y = var('x'), var('y')
    one_minus_x = binary('sub', const(1), x)
    one_plus_x = binary('add', const(1), x)
    denominator = binary('add', square(one_minus_x), square(y))
    numerator = binary('sub', binary('sub', const(1), square(x)), square(y))
    modulus_numerator = binary('add', square(one_plus_x), square(y))
    pairs = [
        ('REAL', binary('add', binary('mul', numerator, one_minus_x),
                       binary('mul', const(2), square(y))),
         binary('mul', one_plus_x, denominator)),
        ('IMAG', binary('sub', binary('mul', binary('mul', const(2), y), one_minus_x),
                       binary('mul', numerator, y)),
         binary('mul', y, denominator)),
        ('MODULUS', binary('add', square(numerator), binary('mul', const(4), square(y))),
         binary('mul', modulus_numerator, denominator)),
    ]
    quotient = dict(schema_version='1.0', model_id='complex-quotient',
        symbols=[dict(name=n, domain='real', assumptions=[]) for n in ('x','y')],
        objects=[dict(math_object_id=ident, kind='scalar', expr=expr) for ident,expr in (
            ('f_real', binary('div', numerator, denominator)),
            ('f_imag', binary('div', binary('mul', const(2), y), denominator)),
            ('f_mod_sq', binary('div', modulus_numerator, denominator)))],
        conditions=[], claims=[], source_refs=['source-obligation-quotient'])
    for component,left,right in pairs:
        name = component.lower()
        quotient['objects'].extend([
            dict(math_object_id=name+'_lhs', kind='scalar', expr=left),
            dict(math_object_id=name+'_rhs', kind='scalar', expr=right)])
        quotient['claims'].append(dict(claim_id='K-QUOTIENT', relation_id='R-QUOT-'+component,
            kind='identity', math_object_id='f_mod_sq' if component == 'MODULUS' else 'f_'+name,
            lhs_object_id=name+'_lhs', rhs_object_id=name+'_rhs',
            conditions=[binary('ne', denominator, const(0))]))
    return {
        'complex_components': {'instruction':'z=x+iy、w=a+ib 的运算可用真实实虚部分量的 scalar/vector AST 表示；本例核对乘法交换律。替换成当前主张与来源ID，不因缺少 Re/Im/conjugate 算子就把可计算分量关系一律改成 abstract。',
                               'model':parse_math_model(components).as_dict()},
        'abstract_source_review': {'instruction':'abstract 仍须引用实际存在、忠实表示论证对象的 math_object_id；未知是需要来源语义审核，不是通过。不得用常量零或无关对象补缺，也不能借 abstract 绕开已有可计算关系。',
                                  'model':parse_math_model(abstract).as_dict()},
        'complex_quotient': {
            'instruction': (
                '生成示例，不是新增验收格式；按当前正文选用，替换主张与来源 ID，不要求其他题照搬本题模型。'
                '正文要表达：z=x+iy、z≠1 时，w=(1+z)/(1-z) 的实部、虚部和模平方。'
                '记 D=(1-x)²+y²、N=1-x²-y²、Q=(1+x)²+y²，候选结果为 u=N/D、v=2y/D、|w|²=Q/D；'
                'D、N、Q 仅是这里的说明简写，实际 AST 全部内联，symbols 仅声明 x,y。'
                '正确核对：从原式得到 (u+iv)(1-x-iy)=1+x+iy，代入候选实虚部，再保留 D≠0 清分母，'
                '分别核对 N(1-x)+2y²=(1+x)D、2y(1-x)-Ny=yD；'
                '结合 u²+v² 核对 N²+4y²=QD，得到模平方。这样把原运算与候选结果联系起来。'
                '三条关系分别使用局部 D≠0，忠实保留 z≠1；不能改成 x≠1 或 y≠0，也不约束无关性质。'
                '反例（不要照抄）：lhs_object_id=f_real、rhs_object_id=f_real，只验证了自己等于自己；'
                '复制同一候选表达式再改名 f_real_copy 也没有核对原式。CAS 即使 pass，也不能据此宣称推导正确。'
                '返修时正文若已正确，只修有问题的对象、关系或条件及必要关联，保留其余内容。'),
            'model':parse_math_model(quotient).as_dict()},
    }


# Provider prompt caching only reuses an identical prefix. Same-for-every-unit
# material goes first, then book-wide context, then this unit (rule 2026-10-16:
# reorder only, content unchanged).
_FIXED_FIRST = ('role_task', 'learner_profile', 'reader_reference_contract', 'input_context_notes',
                'output_schema_example', 'animation_requirement_example', 'theorem_index_example')
_BOOK_WIDE_FIRST = ('chapters', 'reference_catalog')


def _book_wide_first(context):
    if not isinstance(context, dict):
        return context
    if isinstance(context.get('source_context'), dict):
        context = {**context, 'source_context': _book_wide_first(context['source_context'])}
        return {'source_context': context['source_context'],
                **{k: v for k, v in context.items() if k != 'source_context'}}
    return {**{k: context[k] for k in _BOOK_WIDE_FIRST if k in context},
            **{k: v for k, v in context.items() if k not in _BOOK_WIDE_FIRST}}


def _cache_friendly_order(payload):
    ordered = {k: payload[k] for k in _FIXED_FIRST if k in payload}
    ordered.update((k, v) for k, v in payload.items() if k not in ordered and k != 'frozen_context')
    if 'frozen_context' in payload:
        ordered['frozen_context'] = _book_wide_first(payload['frozen_context'])
    return ordered


def build_content_messages(role, content_context, policy, *, tickets=()):
    from .prompt_context import CONTEXT_NOTES, compact_content_context
    if role not in ('author','reviewer','repair'): raise ContractError('unknown content role '+str(role))
    context, compacted = compact_content_context(as_dict(content_context))
    # Keep a single authoritative profile in the prompt, without altering the snapshot.
    source = context.get('source_context', context)
    profile = policy.learner_profile
    if isinstance(source, dict) and isinstance(source.get('learner_profile'), dict):
        profile = {**source.pop('learner_profile'), **profile}
    profile = {key: value for key, value in profile.items() if value or key not in PROFILE_GUIDANCE_FIELDS}
    rules = [load_prompt_asset('content/common.md').text, READER_SUPPORT_RULES,
             THEOREM_INDEX_RULES, CONVENTION_RULES]
    if role == 'reviewer':
        task = (
            '你是正文实质审核者。对照 source_context、读者起点和 author_media 通读 candidate_content（含折叠内容），不改稿。'
            'author_media.requests 在后续 media 阶段按 placement 挂载，正文指图有对应请求就不要报错或发警告。'
            '只返回含 blocking_issues 和 warnings 两个数组的 JSON 对象，每条含非空 message，无问题填空数组。'
        )
        rules.append(REVIEW_STABILITY_RULES)
    else:
        task = load_prompt_asset(f'content/{role}.md').text
    payload = {'role_task':role, 'reader_presentation_example':reader_presentation_example(), 'frozen_context':context,
               'learner_profile':profile}
    if compacted:
        payload['input_context_notes'] = CONTEXT_NOTES
    if role in ('author', 'repair'):
        payload['reader_reference_contract'] = {'rules':
            '[[EXPLAIN:ID|文字]]、[[NOTE:ID|文字]]、[[EXAMPLE:ID|标题]] 对应 explainables、annotations、examples 的 id。'
            '[[CONCEPT:真实ID|文字]] 只用前文目录条目，无合适条目就地解释。路径相对 content，如 /body_markdown。'}
    if role == 'author':
        payload['output_schema_example'] = balanced_authoring_example()
    if role in ('author', 'repair'):
        payload['animation_requirement_example'] = balanced_animation_example()
        payload['theorem_index_example'] = theorem_index_example()
    return [{'role':'system','content':'\n'.join([task, *rules])},
            {'role':'user','content':json.dumps(_cache_friendly_order(payload),ensure_ascii=False,separators=(',', ':'))}]
