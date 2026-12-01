"""Role instructions around one frozen policy and the actual strict V4 schema."""
from __future__ import annotations
import json
from .content_contracts import LessonContentV4, ContentAuthoringV1, LearningCheckV1, as_dict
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
    main = '本节用 n 表示非负整数，即大于或等于零的整数。判断时先与零比较；零符合约定，负整数不符合。'
    proof = '### 证明：零符合约定\n\n零是整数，且 0≥0，因此零满足非负整数的定义。证毕。'
    worked = '### 例题：判断取值\n\n判断 n=2 和 n=-1 是否符合约定。先检查整数条件，再与零比较：2 和 -1 都是整数；2>0，所以 2 符合；-1<0，所以 -1 不符合。'
    takeaway = '### 例题的方法回顾\n\n可迁移的方法是先检查对象是否为整数，再检查它是否大于或等于零；不要把非负误解为严格为正。'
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
    """Small, executable writing example; not an admission schema or quota."""
    return {'content': {
        'title':'非负整数约定（仅演示输出组织，勿照抄到教材）',
        'body_markdown':('> **概念·非负整数**\n> 非负整数是大于或等于零的整数，包括零和正整数。'
            '\n\n本节用 n 表示非负整数。区分非负与正，可看[[EXPLAIN:DEMO-ZERO|零这一边界]]；'
            '判断 n=0 时注意[[NOTE:DEMO-ZERO-PITFALL|非负不是正数]]。'
            '\n\n数轴上，零和右侧的整数点符合约定，负整数不符合。'),
        'explainables':[{'id':'DEMO-ZERO', 'name':'非负与正的区别',
            'what':'非负指大于或等于零；正指严格大于零。',
            'why':'检查边界零，可避免把这两个条件混淆。'}],
        'annotations':[{'id':'DEMO-ZERO-PITFALL', 'kind':'pitfall', 'title':'非负不是正数',
            'markdown':'把非负误读成正数会排除 n=0。代入边界可区分：0≥0 成立，但 0>0 不成立。'}],
        'examples':[{'id':'DEMO-EXAMPLE', 'label':'判断约定的使用范围',
            'statement':'n=0 与 n=-1 哪个符合非负整数约定？',
            'approach':'分别检查它们与零的大小关系。',
            'steps':[{'id':'DEMO-STEP', 'markdown':'0等于零，满足非负；-1小于零，不满足非负。',
                'basis':'非负指大于或等于零。'}],
            'conclusion':'n=0符合，n=-1不符合。'}],
        'learning_checks':[{'id':'DEMO-ZERO-CHECK', 'kind':'boolean', 'source_kind':'derived',
            'statement':'本节允许 n=0。', 'input_spec':{'options':[]},
            'scoring':{'accepted_inputs':[True]}, 'answer':'允许：非负整数包含零，正整数才排除零。'}],
    }, 'media_requirements':{'requests':[{
        'request_key':'DEMO-NUMBER-LINE', 'kind':'image',
        'learning_goal':'区分包含零与排除零的边界条件。',
        'mathematical_objects':'数轴上的整数点 -2,-1,0,1,2。',
        'observe':'把零和右侧整数点同色标出，负整数用另一颜色；突出零归入非负一侧。',
        'caption':'非负整数包括零。', 'alt_text':'数轴上零和正整数被标为非负，负整数在另一侧。',
        'placement':{'target_pointer':'/body_markdown',
            'anchor_text':'数轴上，零和右侧的整数点符合约定，负整数不符合。', 'position':'after'},
    }], 'decisions':[{'target_id':'DEMO-ZERO', 'requirement':'recommended',
        'reason':'用边界点和两侧对比帮助区分非负与正，无须连续变化。',
        'request_ids':['DEMO-NUMBER-LINE']}]}}


def balanced_animation_example():
    """A teaching example, not an animation quota or a new output contract."""
    return {
        'purpose':'演示完整教学讲解如何与动画对应；只参考写法，不构成返修指令或媒体配额，不照搬示例ID、题目或无关媒体。',
        'content':{'title':'复数和的模平方（教学写法示例）',
            'reader_intro':'理解交叉项为何相加为两倍实部，并能避免把共轭项当成相同项。',
            'body_markdown':('> **概念·共轭复数**\n'
                r'> 若 $z=x+iy$，其中 $x,y$ 为实数，则 $\bar z=x-iy$ 称为 $z$ 的共轭复数。'
                '\n\n计算复数和的模平方时，直接套实数平方公式容易混淆交叉项。'
                '先把模平方转成与共轭相乘，才能看清每一项的来源。'
                r'对任意 $v=a+ib$（$a,b$ 为实数），$v\bar v=(a+ib)(a-ib)=a^2-(ib)^2=a^2+b^2=|v|^2$，其中用到 $i^2=-1$。'
                '可对照[[EXPLAIN:DEMO-MOD-SQUARE|乘积形式的用途]]，再看[[EXAMPLE:DEMO-CROSS-TERMS|一般推导]]。'
                '\n\n两个交叉项为什么相加为两倍实部？可看[[NOTE:DEMO-CONJ-INTUITION|平面上的共轭对称]]。'
                '推导仍在例题中完整展开，示意帮助理解对应关系。'),
            'explainables':[{'id':'DEMO-MOD-SQUARE', 'name':'模平方与共轭',
                'what':'这是表达方式的转换；对象仍是同一个复数的模平方。',
                'why':'把模平方化为乘积以后，可以用分配律展开，再辨认每个平方项与交叉项。',
                'markdown':'先写两个因子，再跟踪每个乘积项来自哪一对因子，能避免把两个不同来源的交叉项误当成相同项。正文和例题保留完整等式链，这里只补充选法的观察角度。'}],
            'annotations':[{'id':'DEMO-CONJ-INTUITION', 'kind':'intuition', 'title':'共轭对称与虚部抵消',
                'markdown':r'把 $w=a+ib$ 与 $\bar w=a-ib$ 看成平面中的点 $(a,b)$ 与 $(a,-b)$：实部相同，虚部相反。相加时虚部抵消，留下 $2a=2\operatorname{Re}w$。这是一般共轭关系的直观解释；动画中的数值示意不能替代例题的一般证明。'},
                {'id':'DEMO-CONJ-PITFALL', 'kind':'pitfall', 'title':'共轭项通常不是相同项',
                 'markdown':r'不能把两交叉项直接写成 $2w$。例如 $w=1+i$ 时，$w+\bar w=(1+i)+(1-i)=2$，而 $2w=2+2i$。只有 $w$ 为实数时，$w+\bar w=2w$ 才成立。'}],
            'examples':[{'id':'DEMO-CROSS-TERMS', 'label':'模平方和的交叉项',
            'statement':r'设 $z_1,z_2$ 为任意复数，说明 $|z_1+z_2|^2=|z_1|^2+|z_2|^2+2\operatorname{Re}(z_1\bar z_2)$。',
            'approach':'题目含和的模平方，先改写为和与其共轭相乘；展开后识别交叉项的关系，再决定怎样合并。此方法不要求两复数是实数。',
            'steps':[{'id':'EXPAND', 'markdown':r'$|z_1+z_2|^2=(z_1+z_2)(\bar z_1+\bar z_2)=z_1\bar z_1+z_1\bar z_2+z_2\bar z_1+z_2\bar z_2$。',
                       'basis':'模平方等于自身与共轭的乘积，共轭保持加法，再用分配律。'},
                     {'id':'PAIR', 'markdown':r'令 $w=z_1\bar z_2$，则 $\bar w=\bar z_1z_2=z_2\bar z_1$，所以两个交叉项互为共轭。',
                       'basis':'共轭保持乘法、双重共轭还原及乘法交换律。'},
                     {'id':'COMBINE', 'markdown':r'由 $w+\bar w=2\operatorname{Re}w$，两交叉项合并为 $2\operatorname{Re}(z_1\bar z_2)$，两平方项分别为 $|z_1|^2$ 与 $|z_2|^2$。这里取的是实部；[[NOTE:DEMO-CONJ-PITFALL|为何不是两倍原项]]。',
                       'basis':r'写 $w=a+ib$（$a,b$ 为实数），则 $w+\bar w=(a+ib)+(a-ib)=2a=2\operatorname{Re}w$。'}],
            'conclusion':r'因此对任意复数 $z_1,z_2$，$|z_1+z_2|^2=|z_1|^2+|z_2|^2+2\operatorname{Re}(z_1\bar z_2)$。',
            'key_points':['遇到复数和的模平方，先转成与共轭相乘，再用分配律追踪项的来源。',
                '合并交叉项前先确认它们互为共轭；共轭对相加得到两倍实部，而不是默认两项相同。'],
            'pitfalls':['不要直接套实数的交叉项写法；具体错因和反例见[[NOTE:DEMO-CONJ-PITFALL|为什么不能合成2w]]。']}],
            'learning_checks':[]},
        'media_requirements':{'requests':[{
            'request_key':'DEMO-CROSS-TERMS-MOTION', 'kind':'animation',
            'learning_goal':'跟随交叉项从哪里来、为什么互为共轭以及怎样合并成两倍实部。',
            'mathematical_objects':r'$z_1,z_2,z_1\bar z_2,z_2\bar z_1$ 与完整模平方恒等式。',
            'observe':'同色项从两个因子对应到四项；交叉项配成共轭；虚部抵消后回到一般恒等式。',
            'animation':{
                'initial_state':'显示待说明的模平方式与两个因子，固定公式区和观察区。',
                'steps':['依次对应分配律得到的四项，保留来源，突出两个交叉项。',
                         '令 w 为第一交叉项，把另一项对应到共轭 w；用标为示意的 a+bi 与 a-bi 显示虚部抵消，参照轴保持固定。',
                         '回到一般公式，交叉项合并为两倍实部，保留两模平方项与完整结论。'],
                'key_pauses':['停在四项与来源对应处。','停在共轭配对和虚部抵消处。','停留最终一般恒等式。'],
                'final_state':'完整恒等式保持可见，读者能对应每一项的来源；数值示意不冒充一般证明。'},
            'placement':{'target_pointer':'/examples/0/steps/1/markdown',
                'anchor_text':r'令 $w=z_1\bar z_2$，则 $\bar w=\bar z_1z_2=z_2\bar z_1$，所以两个交叉项互为共轭。', 'position':'after'},
            'caption':'从交叉项的来源到共轭配对，再到两倍实部。',
            'alt_text':'逐步对应两个交叉项，展示它们互为共轭，虚部抵消后相加为两倍实部。'}],
            'decisions':[{'target_id':'DEMO-CROSS-TERMS', 'requirement':'recommended',
                'reason':'读者需连续追踪项的来源、共轭对应与抵消；依次变换比把全部公式并排放在一张图里更容易跟随。',
                'request_ids':['DEMO-CROSS-TERMS-MOTION']}]}}


def theorem_index_example():
    """A local first explanation and the marker a later unit may use."""
    return {
        'purpose': '示例说明首次讲解和后文复用，后文只在目录已有准确条目时使用真实 ID。',
        'later_unit_example': r'先检查除数非零，再用[[CONCEPT:C-DEMO-COMPLEX-INVERSE|非零复数的倒数]]。',
        'content': {
            'body_markdown': '除以一个复数以前，先确认它非零，并说明为什么存在且只有一个倒数。'
                '\n\n[[EXPLAIN:DEMO-INVERSE-THEOREM|非零复数的倒数]]',
            'concepts': [{'role': 'introduced', 'name': '非零复数的倒数',
                          'summary': '每个非零复数都有唯一的乘法逆元。'}],
            'explainables': [{'id': 'DEMO-INVERSE-THEOREM', 'kind': 'theorem',
                'name': '非零复数的倒数',
                'what': r'若 $z=x+iy$ 是非零复数（$x,y$ 为实数），则它有唯一乘法逆元 $z^{-1}=\frac{x-iy}{x^2+y^2}$。',
                'why': '非零复数可以作除数；这个结论给出倒数的具体表达式，并保证结果唯一。',
                'markdown': '',
                'steps': [
                    {'id': 'DEMO-INVERSE-POSITIVE',
                     'markdown': r'由 $z\ne0$，$x,y$ 不同时为零。实数平方非负，至少一个严格为正，因此 $x^2+y^2>0$。令 $w=\frac{x-iy}{x^2+y^2}$，分母非零，所以 $w$ 有定义。',
                     'basis': '复数为零当且仅当实部、虚部都为零；非零实数的平方为正。'},
                    {'id': 'DEMO-INVERSE-PRODUCT',
                     'markdown': r'展开得 $(x+iy)(x-iy)=x^2-ixy+ixy-i^2y^2=x^2+y^2$。于是 $zw=\frac{(x+iy)(x-iy)}{x^2+y^2}=1$；交换因子也有 $wz=1$，故 $w$ 是逆元。',
                     'basis': r'使用复数乘法分配律、交换律及 $i^2=-1$；分母非零，才能约去 $x^2+y^2$。'},
                    {'id': 'DEMO-INVERSE-UNIQUE',
                     'markdown': r'若 $u,v$ 都是 $z$ 的逆元，则 $uz=zv=1$。由结合律，$u=u(zv)=(uz)v=v$，所以逆元唯一。结合上面的构造，$z^{-1}=w=\frac{x-iy}{x^2+y^2}$。',
                     'basis': '单位元与已知的乘法结合律；唯一性由任意两个逆元相等得到，不预先假设唯一。'}]}],
            'examples': [{'id': 'DEMO-INVERSE-USE', 'kind': 'derived_example',
                'label': '计算一个倒数', 'statement': r'求 $1+i$ 的倒数。',
                'approach': '先确认非零，再把实部、虚部代入已证明的倒数公式。',
                'steps': [{'id': 'DEMO-INVERSE-SUBSTITUTE',
                    'markdown': r'$1+i\ne0$，代入 $x=y=1$，得 $(1+i)^{-1}=\frac{1-i}{1^2+1^2}=\frac{1-i}{2}$。',
                    'basis': '[[EXPLAIN:DEMO-INVERSE-THEOREM|非零复数的倒数]]适用于已确认非零的复数。'}],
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
    presentation_rules, separator, _ = load_prompt_asset('content/common.md').text.partition('\n<!-- mode-specific-content -->\n')
    if not separator:
        raise ContractError('content common prompt missing mode-specific boundary')
    shared_rules = '\n'.join((presentation_rules, READER_SUPPORT_RULES, THEOREM_INDEX_RULES,
                              CONVENTION_RULES))
    if role == 'reviewer':
        shared_rules += '\n' + REVIEW_STABILITY_RULES
    common = (
        '面向学习者提供启发式精讲与严谨数学内容：知识、公式、定义域和必要条件必须正确，对照本节原文完整保留全部定义、定理、推论、性质、公式和全部原书例题。'
        '每个核心概念与定理除严谨表述外，用 1–2 句大白话点破直觉；不为定义强加证明，正式证明可选，但实际提供的证明与例题步骤必须严谨完整、每步有依据、不跳步、不循环论证。'
        '主线正文（body_markdown）凝练轻快、篇幅随本节知识量自然伸缩（不设固定字数上下限），只提炼直觉、结论与可迁移方法；全部原书例题放 examples（正文用 [[EXAMPLE:...]] 默认折叠），全部正式证明默认折叠。'
        '正文、解释、批注、例题、自测和图注遵守同一数学标准；原文若有 OCR/LaTeX/错别字错误，依据数学知识修正，涉及数学含义的改动记入 corrections。'
        '不要求构造 AST math_models 或复杂自测 test_cases；缺内部绑定或内部计划字段不构成内容错误。只输出合法 JSON。'
    )
    if role == 'reviewer':
        task = (
            '你是正文实质审核者，一次阅读完整 candidate_content、source_context、读者起点和 author_media。'
            '只输出 JSON 对象，包含 blocking_issues 和 warnings 两个数组（每条含非空 message，可附位置和修改要求；无问题时返回空数组）。'
            '聚焦真正影响正确性与理解的实质问题：数学对不对、必要条件全不全、原书结论与例题有没有漏、核心概念直觉讲没讲透、已提供的证明或例题推导有没有跳步或硬错。'
            '硬错放入 blocking_issues（写清位置、原句/公式、原因与修改要求）；表达优化与可选建议放入 warnings。'
            '必须遵守以下审核口径，避免误判：'
            '1. author_media 中的 requests 将在后续 media 阶段渲染并自动挂载到 placement 位置；正文出现“如图/见下图/对照示意图”且 author_media.requests 中有对应请求时完全合法，绝不要报错或发警告。'
            '2. 例题（examples）与正式证明默认折叠、主线随知识量自然伸缩并保持凝练是正确阅读组织，审核时完整阅读折叠内容，不要因折叠或主线精炼而退回。'
            '3. learning_checks 为可选（0–2 题即可），不因未出题、未写复杂 test_cases 或未建 math_models AST 判错；仅核对已提供自测的题意、选项、答案与解释是否正确。'
            '4. 核对本节 content.concepts 的 summary 是否与正文和教材一致并含全部必要条件；复审对照 previous_issues，已修复项省略，未修复或新硬错保留。不修改正文。'
        )
    else:
        task = (
            '你是教材内容与媒体需求作者，返回完整 ContentAuthoringV1 JSON（content 为 LessonContentV4，media_requirements 为 AuthorMediaRequirementsV1）。'
            '写作风格采用 3Blue1Brown 启发式精讲：'
            '1. 开篇抓人：禁止“上一节……本节……下一节……”套话开头，直接用具体问题、直观矛盾或真实场景引出需求。'
            '2. 点破灵魂直觉：每个核心概念/定理除准确公式与必要条件外，用 1–2 句大白话点破“为什么要这样定义 / 它直觉上在说什么”。'
            '3. 主线凝练 + 完整保留：主线篇幅随本节知识量自然伸缩（不设固定字数上下限），全部定义、定理、公式、条件和全部原书例题必须完整保留；原书例题全部写入 examples（正文用 [[EXAMPLE:ID|标题]] 默认折叠），全部正式证明默认折叠（放 theorem 对象的 steps/markdown 或独立“证明：”……“证毕。”段），主线只留直觉、结论与可迁移方法。'
            '4. 概念与补充：本节首次讲清且后文可复用的定义/定理登记在 content.concepts（{"role":"introduced","name":"...","summary":"..."}）；首次定理用 kind="theorem" 的 explainables 并独立一段 [[EXPLAIN:ID|名称]] 内嵌；前文概念用 reference_catalog 中的真实 ID 写 [[CONCEPT:ID|文字]]；细解释放 explainables，易错/直觉放 annotations（kind=pitfall/intuition），在正文对应词句处短链接，不凑卡数。'
            '5. 轻量化自测：learning_checks 可选（0–2 道直觉辨析题即可，不强求）；选择题用 kind="choice"（options=[{id,label}]、accepted_inputs 填正确选项 ID），判断题用 kind="boolean"（options=[]、accepted_inputs 填 [true]/[false]），给简明题意、答案和 1 句解释，无需构造复杂 test_cases。'
            '6. 媒体与交互分工（media_requirements）：Manim 静态图（image）与教学动画（animation）是视觉主力——静态结构/几何构造/并置对比提 image，连续变化/推导追踪/多路线对比提 animation（给 initial_state/steps/key_pauses/final_state；placement 填 target_pointer、owner_id、step_id 和精确 anchor_text）；纯符号约定选 none。'
            '交互实验室（plane-lab 2D / space-lab 3D）仅作探索增强，严禁替代核心 image 或 animation！当 frozen_context.interaction_capabilities.available 为 true 且维度严格匹配（2D 用 plane-lab，3D 共面/空间用 space-lab，绝不用 2D 凑 3D）时，请为交互单独设一个探索目标 goal_id（decisions 中设 handled_by="interaction"、request_ids=[]，并在 teaching_evidence 中为该 goal_id 绑定对应 reader_pointer 如 /body_markdown），同时照常为本节核心几何构造与推导保留独立的 image/animation 请求。'
        )
        if role == 'repair':
            task += (
                '返修模式：以 frozen_context.content 为底稿，仅修复 issues 明确指出的硬错及必要关联，'
                '未涉及的正文、直觉、例题、链接和媒体保持原样；若核心定义或条件有改动，同步修正 content.concepts 中对应的 summary。'
                '未涉及媒体改动时省略 media_requirements（宿主沿用原需求）；确需调整媒体时同次返回，保留未涉及的原有 request_key 与顺序。'
            )
    payload = {'role_task':role, 'reader_presentation_example':reader_presentation_example(), 'frozen_context':context,
               'learner_profile':policy.learner_profile}
    if compacted:
        payload['input_context_notes'] = CONTEXT_NOTES
    if role in ('author', 'repair'):
        payload['reader_reference_contract'] = {'rules':
            '在正文需要处使用 [[EXPLAIN:ID|短文字]]、[[NOTE:ID|短文字]]、[[EXAMPLE:ID|标题]]，对应 content.explainables/annotations/examples 中的已有 id；'
            '复用前文概念用 [[CONCEPT:真实ID|文字]]（ID 取自 reference_catalog），无合适条目时就地写解释并用 EXPLAIN，不编造目录 ID。'
            '所有链接放在公式 $…$ / $$…$$ 外部；首次定理用独立 EXPLAIN 段内嵌（核心可见、证明默认折叠）。'
            '路径相对于 content（如 /body_markdown、/examples/0/steps/0/markdown）。'}
    if role == 'author':
        payload['output_schema_example'] = balanced_authoring_example()
    if role in ('author', 'repair'):
        payload['animation_requirement_example'] = balanced_animation_example()
        payload['theorem_index_example'] = theorem_index_example()
    return [{'role':'system','content':task+'\n'+common+'\n'+shared_rules},
            {'role':'user','content':json.dumps(_cache_friendly_order(payload),ensure_ascii=False)}]
