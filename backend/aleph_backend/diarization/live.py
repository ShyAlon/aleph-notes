"""Conservative session-scoped voice matching; labels never reset per chunk."""
import json
import numpy as np


def unit(vector):
    vector=np.asarray(vector,dtype=float)
    if vector.ndim!=1 or not len(vector) or not np.isfinite(vector).all():return None
    norm=np.linalg.norm(vector)
    return vector/norm if norm>0 else None


def match_speakers(profiles, candidates):
    """Return local→stable labels and new anchors. Ambiguous voices stay unknown.

    Thresholds are conservative heuristics, not calibrated identity probabilities.
    Fixed anchors avoid progressively drifting into another person's identity.
    """
    known={p['speaker']:unit(json.loads(p['embedding_json'])) for p in profiles}
    known={k:v for k,v in known.items() if v is not None}
    issued=[int(p['speaker'].split('#')[-1]) for p in profiles if p['speaker'].split('#')[-1].isdigit()]
    number=max(issued+[0])
    added=[];mapping={};used=set()
    for candidate in candidates:
        label=candidate['speaker'];vector=unit(candidate['embedding'])
        if vector is None or candidate['seconds']<2:
            mapping[label]=None;continue
        scores=sorted([(float(np.dot(vector,anchor)),name) for name,anchor in known.items() if len(vector)==len(anchor)],reverse=True)
        if known and not scores:
            mapping[label]=None;continue
        best,name=scores[0] if scores else (-1,None)
        second=scores[1][0] if len(scores)>1 else -1
        if best>=.75 and best-second>=.10 and name not in used:
            mapping[label]=name;used.add(name)
        elif best<.40 and candidate['seconds']>=3:
            number+=1
            stable=f'Speaker #{number}'
            known[stable]=vector;used.add(stable);mapping[label]=stable
            added.append(dict(speaker=stable,embedding_json=json.dumps(vector.tolist())))
        else:mapping[label]=None
    return mapping,added


def visible_segments(rows, only):
    if not only:return rows
    return [r for r in rows if not r.get('speaker') or r['speaker']==only or r.get('speaker_uncertain')]
