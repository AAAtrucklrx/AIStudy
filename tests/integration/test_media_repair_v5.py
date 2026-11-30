"""Stage ownership and real static repair work under frozen original standards."""
from copy import deepcopy
import json
from aiforstudy.core.digest import digest_of
from support.static_ticket_case import technical_ticket
from aiforstudy.blocks.media.execution import execute_static
from test_semantic_static_media import case,vector,geom_spec


def test_actual_static_default_layout_is_repairable_without_changing_math(tmp_path):
    c,a,r=case(objects=[vector('a',[2,1]),vector('b',[1,2]),vector('c',[3,3])]);r['spec']=geom_spec()
    first=execute_static(r,content=c,approval=a,out_dir=tmp_path)
    assert first['state']=='rendered',first['reason']
    resource=next(row for row in first['resources'] if row['kind']=='spec')
    spec=json.loads((tmp_path/resource['relative_path']).read_text())
    assert spec['layout']['font_size']==24
    ticket=technical_ticket(unit_id='U',artifact_id='media:'+r['request_id'],artifact_hash=first['spec_hash'],
        problem='font needs more margin',source=c['body_markdown'],owner='visual_planner',kind='visual_layout',
        allowed_paths=('/spec/layout/font_size',),rule='MEDIA_LABEL_READABILITY',
        action='increase to32',expected='readable at390').as_dict()
    class Client:
        def chat_json(self,messages,**kw):
            data=json.loads(messages[1]['content'])
            return {'data':{'patches':[{'schema_version':'MediaPatchV2','request_id':r['request_id'],
                'ticket_id':ticket['ticket_id'],'base_spec_hash':data['base_spec_hash'],
                'operations':[{'op':'replace','path':'/layout/font_size','value':32}]}]}}
    second=execute_static(r,content=c,approval=a,out_dir=tmp_path,client=Client(),repair_context=[ticket],previous=first)
    assert second['state']=='rendered',second['reason']
    assert second['static_product']['layout']['font_size']==32
    assert second['static_product']['data']==first['static_product']['data']
    assert second['static_product']['object_bindings']==first['static_product']['object_bindings']
    assert second['spec_hash']!=first['spec_hash']
