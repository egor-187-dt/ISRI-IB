"""Создать SVG и редактируемые draw.io из проверенного снимка схемы."""
from collections import defaultdict
import heapq
import html
import json
from pathlib import Path
import random
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
DATA = json.loads((ROOT / 'schema_relationships.json').read_text(encoding='utf-8'))
DOMAIN = DATA['domain']
ORDER = [('users','role_id'),('incidents','author_id'),('incidents','assignee_id'),('incidents','category_id'),
         ('incidents','status_id'),('incidents','asset_id'),('incident_history','incident_id'),('incident_history','actor_id'),
         ('incident_history','status_id'),('users_groups','user_id'),('users_groups','group_id'),('auth_group_permissions','group_id'),
         ('auth_group_permissions','permission_id'),('users_user_permissions','user_id'),('users_user_permissions','permission_id'),
         ('auth_permission','content_type_id'),('django_admin_log','user_id'),('django_admin_log','content_type_id')]
EDGES = []
for index,key in enumerate(ORDER,1):
    edge = next(item.copy() for item in DATA['foreign_keys'] if (item['child'],item['fk']) == key)
    edge['id'] = f'R{index:02}'
    EDGES.append(edge)

POSITIONS = {
 'roles':(80,200), 'users':(560,200), 'assets':(560,760), 'categories':(560,1060),
 'statuses':(1080,1400), 'incidents':(1080,520), 'incident_history':(560,1400),
 'work_schedule':(80,1860), 'system_policy':(560,1860),
 'users_groups':(1740,200), 'auth_group':(2260,200), 'auth_group_permissions':(2260,640),
 'auth_permission':(2780,640), 'users_user_permissions':(1740,660),
 'django_admin_log':(1740,1160), 'django_content_type':(2780,1200),
 'django_session':(2260,1840), 'django_migrations':(2780,1840),
}
W = 380
STEP = 20


def node_info(table):
    columns = DATA['tables'][table]['columns']
    constraints = DATA['tables'][table]['constraints']
    pk = {col for c in constraints.values() if c['primary_key'] for col in c['columns']}
    fk = {edge['fk'] for edge in EDGES if edge['child'] == table}
    unique = {c['columns'][0] for c in constraints.values() if c['unique'] and not c['primary_key'] and len(c['columns']) == 1}
    pairs = [c['columns'] for c in constraints.values() if c['unique'] and len(c['columns']) > 1]
    rows = []
    for col in columns:
        key = ','.join(tag for flag,tag in [(col['name'] in pk,'PK'),(col['name'] in fk,'FK'),(col['name'] in unique,'UQ')] if flag)
        datatype = col['type'].replace('character varying','varchar').replace('timestamp with time zone','timestamptz').replace('time without time zone','time')
        rows.append((key,col['name'],datatype + (' ?' if col['nullable'] else ''),col['name'] in fk))
    height = max(200, ((70+len(rows)*24+len(pairs)*25+19)//20)*20)
    x,y = POSITIONS[table]
    return {'x':x,'y':y,'w':W,'h':height,'rows':rows,'pairs':pairs}


def route(nodes, edges, width, height):
    ports = {}
    sides = defaultdict(list)
    for edge in edges:
        for table,other,kind in [(edge['parent'],edge['child'],'s'),(edge['child'],edge['parent'],'t')]:
            node,peer=nodes[table],nodes[other]
            dx = peer['x']-node['x']
            side = ('bottom' if peer['y']>node['y'] else 'top') if abs(dx)<40 else ('right' if dx>0 else 'left')
            sides[(table,side)].append((peer['y'] if side in ('left','right') else peer['x'],edge['id'],kind))
    for (table,side), items in sides.items():
        node=nodes[table]
        for i,(_,edge_id,kind) in enumerate(sorted(items)):
            if side in ('left','right'):
                anchor=(node['x']+(node['w'] if side=='right' else 0),node['y']+80+i*40)
                outside=(anchor[0]+(40 if side=='right' else -40),anchor[1])
            else:
                anchor=(node['x']+80+i*60,node['y']+(node['h'] if side=='bottom' else 0))
                outside=(anchor[0],anchor[1]+(40 if side=='bottom' else -40))
            ports[(edge_id,kind)]=(anchor,outside,side)
    blocked=set()
    for node in nodes.values():
        for x in range(node['x']-20,node['x']+node['w']+21,20):
            for y in range(node['y']-20,node['y']+node['h']+21,20):
                blocked.add((x,y))

    def attempt(order):
        used=defaultdict(set)
        paths={}
        crossings=0
        for edge in order:
            source,start,ss=ports[(edge['id'],'s')]
            target,goal,ts=ports[(edge['id'],'t')]
            frontier=[(0,0,start[0],start[1],-1)]
            costs={(start[0],start[1],-1):0}
            previous={}
            finish=None
            while frontier:
                _,cost,x,y,direction=heapq.heappop(frontier)
                state=(x,y,direction)
                if cost!=costs.get(state): continue
                if (x,y)==goal: finish=state;break
                for k,(dx,dy) in enumerate([(20,0),(-20,0),(0,20),(0,-20)]):
                    point=(x+dx,y+dy)
                    if not (30<=point[0]<=width-30 and 150<=point[1]<=height-130):continue
                    if point in blocked and point not in (start,goal):continue
                    orientation=0 if dx else 1
                    # Parallel tracks must never share cells. Perpendicular crossings are penalized and shown as bridges.
                    if orientation in used[point] and point not in (start,goal):continue
                    cross=bool(used[point]) and orientation not in used[point]
                    score=cost+20+(12 if direction!=-1 and k!=direction else 0)+(1500 if cross else 0)
                    nxt=(point[0],point[1],k)
                    if score<costs.get(nxt,10**12):
                        costs[nxt]=score;previous[nxt]=state
                        heuristic=abs(point[0]-goal[0])+abs(point[1]-goal[1])
                        heapq.heappush(frontier,(score+heuristic,score,*point,k))
            if finish is None:return None
            points=[]
            while True:
                points.append((finish[0],finish[1]))
                if finish not in previous:break
                finish=previous[finish]
            points=list(reversed(points))
            path=[source]+points+[target]
            for a,b in zip(path,path[1:]):
                orientation=0 if a[1]==b[1] else 1
                length=int(abs(a[0]-b[0])+abs(a[1]-b[1]))
                for offset in range(0,length+1,20):
                    point=(int(a[0]+(b[0]-a[0])*offset/max(length,1)),int(a[1]+(b[1]-a[1])*offset/max(length,1)))
                    if used[point] and orientation not in used[point]:crossings+=1
                    used[point].add(orientation)
            compact=[path[0]]
            for i in range(1,len(path)-1):
                a,b,c=compact[-1],path[i],path[i+1]
                if (a[0]==b[0]==c[0]) or (a[1]==b[1]==c[1]):continue
                compact.append(b)
            compact.append(path[-1])
            paths[edge['id']]=compact
        return crossings,paths
    best=None
    for seed in range(8):
        ordered=sorted(edges,key=lambda edge:abs(nodes[edge['parent']]['x']-nodes[edge['child']]['x'])+abs(nodes[edge['parent']]['y']-nodes[edge['child']]['y']),reverse=seed%2==0)
        if seed>1: random.Random(seed).shuffle(ordered)
        candidate=attempt(ordered)
        if candidate and (best is None or candidate[0]<best[0]):best=candidate
        if best and best[0]==0:break
    if best is None: raise ValueError('No routing found')
    return best,ports


def escape(value):
    return html.escape(str(value),quote=True)


def generate(name, full):
    tables=list(DATA['tables']) if full else DOMAIN
    nodes={table:node_info(table) for table in tables}
    edges=EDGES if full else [edge for edge in EDGES if edge['group']=='domain']
    width,height=(3260,2280) if full else (1560,2280)
    (crossings,paths),ports=route(nodes,edges,width,height)
    title='Полная физическая ER-диаграмма' if full else 'Предметная физическая ER-диаграмма'
    subtitle=f"helpdesk_app · public · {len(nodes)} таблиц · {len(edges)} внешних ключей · PostgreSQL, 27.11.2026"
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
         '<rect width="100%" height="100%" fill="#f4f6f8"/>',
         f'<text x="50" y="48" font-family="Arial" font-size="27" font-weight="bold" fill="#223548">{title}</text>',
         f'<text x="50" y="80" font-family="Arial" font-size="16" fill="#526574">{subtitle}</text>',
         '<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8" fill="none" stroke="#526574" stroke-width="1.2"/></marker></defs>']
    mx=ET.Element('mxfile',host='app.diagrams.net',version='24.7.17')
    diagram=ET.SubElement(mx,'diagram',id=name,name=title)
    model=ET.SubElement(diagram,'mxGraphModel',dx=str(width),dy=str(height),grid='1',gridSize='20',page='1',pageWidth=str(width),pageHeight=str(height))
    root=ET.SubElement(model,'root');ET.SubElement(root,'mxCell',id='0');ET.SubElement(root,'mxCell',id='1',parent='0')

    def vertex(id,value,x,y,w,h,style):
        cell=ET.SubElement(root,'mxCell',id=id,value=value,style=style,vertex='1',parent='1')
        ET.SubElement(cell,'mxGeometry',x=str(x),y=str(y),width=str(w),height=str(h),attrib={'as':'geometry'})

    for id,x,w,heading in [('domain',40,1460,'ПРЕДМЕТНЫЕ ТАБЛИЦЫ')]+([('django',1660,1560,'СЛУЖЕБНЫЕ ТАБЛИЦЫ DJANGO')] if full else []):
        svg.append(f'<rect x="{x}" y="110" width="{w}" height="2040" rx="12" fill="#eef2f5" stroke="#cad3db"/>')
        svg.append(f'<text x="{x+20}" y="140" font-family="Arial" font-size="16" font-weight="bold" fill="#526574">{heading}</text>')
        vertex('group_'+id,heading,x,110,w,2040,'rounded=1;fillColor=#eef2f5;strokeColor=#cad3db;verticalAlign=top;align=left;spacingLeft=20;spacingTop=8;fontStyle=1;fontColor=#526574;fontSize=16;')
    vertex('title',title+' — '+subtitle,40,20,width-80,65,'text;html=1;align=left;fontSize=22;fontStyle=1;strokeColor=none;fillColor=none;')

    # Edges below nodes. White halo creates an unambiguous overpass if routing needs a perpendicular crossing.
    endpoint_boxes = []
    for edge in edges:
        points=paths[edge['id']]
        points_text=' '.join(f'{x},{y}' for x,y in points)
        svg.append(f'<polyline points="{points_text}" fill="none" stroke="#f4f6f8" stroke-width="7" stroke-linejoin="round"/>')
        svg.append(f'<polyline data-relation="{edge["id"]}" points="{points_text}" fill="none" stroke="#526574" stroke-width="1.8" stroke-linejoin="round" marker-end="url(#arrow)"/>')
        sa,_,ss=ports[(edge['id'],'s')];ta,_,ts=ports[(edge['id'],'t')]
        style=f'edgeStyle=none;rounded=0;html=1;jumpStyle=arc;jumpSize=8;strokeColor=#526574;strokeWidth=1.8;endArrow=classic;endFill=0;'
        s_node,t_node=nodes[edge['parent']],nodes[edge['child']]
        style+=f'exitX={(sa[0]-s_node["x"])/s_node["w"]};exitY={(sa[1]-s_node["y"])/s_node["h"]};entryX={(ta[0]-t_node["x"])/t_node["w"]};entryY={(ta[1]-t_node["y"])/t_node["h"]};'
        cell=ET.SubElement(root,'mxCell',id=edge['id'],value='',style=style,edge='1',parent='1',source=edge['parent'],target=edge['child'])
        geometry=ET.SubElement(cell,'mxGeometry',relative='1',attrib={'as':'geometry'})
        array=ET.SubElement(geometry,'Array',attrib={'as':'points'})
        for x,y in points[1:-1]:ET.SubElement(array,'mxPoint',x=str(x),y=str(y))
        for anchor,side,text,tag in [(sa,ss,('0..1' if edge['nullable'] else '1'),'s'),
                                     (ta,ts,'0..N','t')]:
            x,y=anchor
            if side=='right':x+=10;y-=10
            elif side=='left':x-=48;y-=10
            elif side=='top':x+=8;y-=12
            else:x+=8;y+=24
            endpoint_boxes.append((x-3,y-17,44,22))
            svg.append(f'<rect x="{x-3}" y="{y-16}" width="44" height="20" fill="#f4f6f8"/>')
            svg.append(f'<text x="{x}" y="{y}" font-family="Arial" font-size="13" font-weight="bold" fill="#334f64">{escape(text)}</text>')
            vertex(edge['id']+'_'+tag,text,x-3,y-17,44,22,'text;html=1;align=left;strokeColor=none;fillColor=#f4f6f8;fontColor=#334f64;fontSize=13;fontStyle=1;')

    def overlap(a,b):
        return max(a[0],b[0])<min(a[0]+a[2],b[0]+b[2]) and max(a[1],b[1])<min(a[1]+a[3],b[1]+b[3])

    label_boxes = endpoint_boxes[:]
    for edge in edges:
        segments = sorted(zip(paths[edge['id']],paths[edge['id']][1:]),key=lambda seg:abs(seg[0][0]-seg[1][0])+abs(seg[0][1]-seg[1][1]),reverse=True)
        found = None
        for a,b in segments:
            for fraction in (.5,.33,.66):
                mid_x,mid_y=a[0]+(b[0]-a[0])*fraction,a[1]+(b[1]-a[1])*fraction
                for offset in (0,-34,20,-54,40):
                    box=(mid_x-16,mid_y-9+offset,32,18) if a[1]==b[1] else (mid_x-16+offset,mid_y-9,32,18)
                    if any(overlap(box,(n['x'],n['y'],n['w'],n['h'])) for n in nodes.values()):continue
                    if any(overlap(box,other) for other in label_boxes):continue
                    obstruction=False
                    for other_id,other_path in paths.items():
                        if other_id == edge['id']:continue
                        for p,q in zip(other_path,other_path[1:]):
                            if p[0]==q[0]:
                                hit=box[0]-2<p[0]<box[0]+box[2]+2 and max(min(p[1],q[1]),box[1])<min(max(p[1],q[1]),box[1]+box[3])
                            else:
                                hit=box[1]-2<p[1]<box[1]+box[3]+2 and max(min(p[0],q[0]),box[0])<min(max(p[0],q[0]),box[0]+box[2])
                            obstruction|=hit
                    if not obstruction:found=box;break
                if found:break
            if found:break
        assert found is not None,edge['id']
        x,y,w,h=found
        label_boxes.append(found)
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" fill="#f4f6f8"/>')
        svg.append(f'<text x="{x+w/2}" y="{y+15}" text-anchor="middle" font-family="Arial" font-size="13" font-weight="bold" fill="#334f64">{edge["id"]}</text>')
        vertex(edge['id']+'_label',edge['id'],x,y,w,h,'text;html=1;align=center;fillColor=#f4f6f8;strokeColor=none;fontColor=#334f64;fontSize=13;fontStyle=1;')

    for table,node in nodes.items():
        x,y,w,h=node['x'],node['y'],node['w'],node['h']
        color='#344f65' if table in DOMAIN else '#657382'
        svg.extend([f'<rect data-table="{table}" x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="#ffffff" stroke="#95a5b3"/>',
                    f'<path d="M{x+5},{y} H{x+w-5} Q{x+w},{y} {x+w},{y+5} V{y+40} H{x} V{y+5} Q{x},{y} {x+5},{y}" fill="{color}"/>',
                    f'<text x="{x+14}" y="{y+27}" font-family="Arial" font-size="18" font-weight="bold" fill="#ffffff">{table}</text>'])
        body=[f'<div style="background:{color};color:#fff;padding:10px;font-weight:bold;font-size:18px">{table}</div><div style="padding:8px">']
        for index,(key,column,datatype,is_fk) in enumerate(node['rows']):
            row_y=y+64+index*24
            shade='#345875' if is_fk else '#263746'
            svg.append(f'<text x="{x+12}" y="{row_y}" font-family="Consolas,monospace" font-size="13" fill="{shade}">{escape(key)}</text>')
            svg.append(f'<text x="{x+72}" y="{row_y}" font-family="Consolas,monospace" font-size="14" fill="{shade}">{column}</text>')
            svg.append(f'<text x="{x+w-12}" y="{row_y}" text-anchor="end" font-family="Consolas,monospace" font-size="12" fill="#667786">{escape(datatype)}</text>')
            body.append(f'<div style="font-family:monospace;font-size:13px;line-height:24px;color:{shade}">{escape(key):6} {escape(column)} <span style="color:#667786">{escape(datatype)}</span></div>')
        for i,pair in enumerate(node['pairs']):
            text='UQ ('+', '.join(pair)+')'
            svg.append(f'<text x="{x+12}" y="{y+64+len(node["rows"])*24+i*25}" font-family="Arial" font-size="12" fill="#7a6245">{escape(text)}</text>')
            body.append('<div style="color:#7a6245;font-size:12px">'+escape(text)+'</div>')
        body.append('</div>')
        vertex(table,''.join(body),x,y,w,h,'rounded=1;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacing=0;fillColor=#ffffff;strokeColor=#95a5b3;overflow=hidden;')
    legend='Стрелка: родительский PK → дочерний FK. У родителя 1 / 0..1; у ребёнка 0..N. ? = NULL допустим; UQ = UNIQUE.'
    svg.append(f'<text x="50" y="2200" font-family="Arial" font-size="16" fill="#334f64">{escape(legend)}</text>')
    note='R01–R09: предметные связи. '+'R10–R18: служебные; M:N раскрыты через промежуточные таблицы.' if full else 'R01–R09: см. таблицу отношений в ERD_AND_RELATIONSHIPS.md. work_schedule и system_policy не имеют FK.'
    svg.append(f'<text x="50" y="2232" font-family="Arial" font-size="15" fill="#526574">{escape(note)}</text>')
    bridge_note='Разрыв / мостик на пересечении линий: связи между линиями нет. Наложенных общих отрезков нет.'
    svg.append(f'<text x="50" y="2263" font-family="Arial" font-size="14" fill="#526574">{escape(bridge_note)}</text>')
    vertex('legend',legend+'<br/>'+note+'<br/>'+bridge_note,40,2170,width-80,100,'text;html=1;align=left;fontSize=15;strokeColor=none;fillColor=none;')
    svg.append('</svg>')
    (ROOT/(name+'.svg')).write_text('\n'.join(svg),encoding='utf-8')
    ET.ElementTree(mx).write(ROOT/(name+'.drawio'),encoding='utf-8',xml_declaration=True)
    for a,one in nodes.items():
        for b,two in nodes.items():
            if a>=b:continue
            assert not (max(one['x'],two['x'])<min(one['x']+one['w'],two['x']+two['w']) and max(one['y'],two['y'])<min(one['y']+one['h'],two['y']+two['h'])),(a,b)
    # Orthogonal edges may touch their own endpoints, but never enter any table interior.
    for edge_id,points in paths.items():
        for a,b in zip(points,points[1:]):
            for table,node in nodes.items():
                if a[0]==b[0]:
                    intersects=node['x']<a[0]<node['x']+node['w'] and max(min(a[1],b[1]),node['y'])<min(max(a[1],b[1]),node['y']+node['h'])
                else:
                    intersects=node['y']<a[1]<node['y']+node['h'] and max(min(a[0],b[0]),node['x'])<min(max(a[0],b[0]),node['x']+node['w'])
                assert not intersects,(edge_id,table,a,b)
    overlaps=[]
    intersections=set()
    for index,first in enumerate(edges):
        for second in edges[index+1:]:
            for a,b in zip(paths[first['id']],paths[first['id']][1:]):
                for c,d in zip(paths[second['id']],paths[second['id']][1:]):
                    if a[0]==b[0]==c[0]==d[0] and max(min(a[1],b[1]),min(c[1],d[1]))<min(max(a[1],b[1]),max(c[1],d[1])):
                        overlaps.append((first['id'],second['id']))
                    elif a[1]==b[1]==c[1]==d[1] and max(min(a[0],b[0]),min(c[0],d[0]))<min(max(a[0],b[0]),max(c[0],d[0])):
                        overlaps.append((first['id'],second['id']))
                    elif (a[0]==b[0]) != (c[0]==d[0]):
                        v1,v2,h1,h2=(a,b,c,d) if a[0]==b[0] else (c,d,a,b)
                        if min(v1[1],v2[1])<=h1[1]<=max(v1[1],v2[1]) and min(h1[0],h2[0])<=v1[0]<=max(h1[0],h2[0]):
                            intersections.add((first['id'],second['id'],v1[0],h1[1]))
    assert not overlaps,overlaps
    print(name, len(nodes),'tables',len(edges),'edges','parallel overlaps: 0; overpasses:',len(intersections),'geometry checks OK')
    return {'name':name,'nodes':len(nodes),'edges':len(edges),'parallel_overlaps':0,'crossings_with_overpass':len(intersections),'geometry_ok':True}


if __name__ == '__main__':
    results=[generate('erd_domain',False),generate('erd_full',True)]
    (ROOT/'diagram_validation.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
