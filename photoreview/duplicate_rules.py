"""Stable, reversible separation rules for duplicate candidates."""
def read_rules(db):
    import json
    return [dict(id=row[0],**json.loads(row[1]),created=row[2])
            for row in db.execute('SELECT id,data,created FROM duplicate_rejections ORDER BY created,id')]


def compile_rules(rules):
    labels={}
    for rule in rules:
        for index,group in enumerate(rule['groups']):
            for ident in group:
                labels.setdefault(ident,{})[rule['id']]=index
    return labels


def blocked(a,b,labels):
    left,right=labels.get(a,{}),labels.get(b,{})
    return any(key in right and right[key]!=value for key,value in left.items())


class DuplicateSets:
    """Prevent a rejected pair reconnecting through a third candidate."""
    def __init__(self,ids,labels):
        self.parent={ident:ident for ident in ids}
        self.size={ident:1 for ident in ids}
        self.labels={ident:dict(labels.get(ident,{})) for ident in ids}

    def root(self,ident):
        while self.parent[ident]!=ident:
            self.parent[ident]=self.parent[self.parent[ident]]
            ident=self.parent[ident]
        return ident

    def compatible(self,a,b):
        a,b=self.root(a),self.root(b)
        return a!=b and not any(key in self.labels[b] and self.labels[b][key]!=value
                               for key,value in self.labels[a].items())

    def join(self,a,b):
        a,b=self.root(a),self.root(b)
        if not self.compatible(a,b):return
        if self.size[a]<self.size[b]:a,b=b,a
        self.parent[b]=a;self.size[a]+=self.size[b]
        self.labels[a].update(self.labels.pop(b))


def filter_evidence(ident,candidates,rules,labels,names=None):
    if not labels.get(ident):return candidates
    if names is None:names={name:other for rule in rules for other,name in rule.get('names',{}).items()}
    result=[]
    for candidate in candidates:
        if candidate.get('source')=='Duplicate':
            other=candidate.get('source_id')
            if not other:
                text=candidate.get('text','')
                other=next((value for name,value in names.items() if text==name or text.startswith(name+': ')),None)
            if other and blocked(ident,other,labels):continue
        result.append(candidate)
    return result
