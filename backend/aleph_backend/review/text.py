"""Recognize cosmetic-only suggestions without erasing word boundaries."""
import re
import unicodedata

QUOTES = frozenset("'\"‘’“”׳״")


def wording(text):
    text=unicodedata.normalize('NFC',text).casefold()
    normalized=''.join('' if c in QUOTES else ' ' if unicodedata.category(c).startswith('P') else c for c in text)
    return tuple(re.findall(r'[^\W_]+|[^\w\s]',normalized))


def cosmetic(proposal):
    return (not proposal['blocked'] and proposal['original']!=proposal['proposed']
            and wording(proposal['original'])==wording(proposal['proposed']))


def bulk_eligible(proposal):
    return (not dict(proposal).get('audio_unresolved',0) and proposal['decision']=='pending' and not proposal['blocked']
            and proposal['original']!=proposal['proposed'] and not cosmetic(proposal))


def protected_facts(text):
    """Conservative fingerprints for numbers, charges, formulae and units."""
    numbers=re.findall(r'[+−-]?\d+(?:[.,:/-]\d+)*(?:\s*(?:nm|µm|μm|mm|cm|mM|mol|mL|eV|°C|K|%))?(?:[+−-])?',text)
    elements=set('H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og'.split())
    acronyms={'DLVO','FCC','HCP','BCC','LSPR','UV','XRD','TEM','SEM','EDX','NMR','FTIR','AFM','PL'}
    formulas=[]
    for token in re.findall(r'(?<![A-Za-z])(?:[A-Z][a-z]?\d*)+(?:[+−-]\d*|\d*[+−-])?(?![A-Za-z])',text):
        symbols=re.findall('[A-Z][a-z]?',token)
        if token not in acronyms and symbols and all(s in elements for s in symbols) and (len(symbols)>1 or re.search('[a-z0-9+−-]',token)):formulas.append(token)
    return numbers,formulas+re.findall(r'Δ\s*[A-Za-zΑ-Ωα-ω]',text)


def unsupported_completion(original,proposed):
    from difflib import SequenceMatcher
    before,after=wording(original),wording(proposed)
    return any(tag=='insert' and j2>j1 for tag,i1,i2,j1,j2 in SequenceMatcher(None,before,after).get_opcodes())


def grammar_only(original,proposed):
    from difflib import SequenceMatcher
    before,after=wording(original),wording(proposed)
    def stem(word):
        word=word.translate(str.maketrans('ךםןףץ','כמנפצ'))
        if re.fullmatch(r'[א-ת]+',word):
            for suffix in ('ימ','ות','ה'):
                if word.endswith(suffix) and len(word)-len(suffix)>=3:return word[:-len(suffix)]
        return word
    changes=[(tag,before[i:j],after[k:l]) for tag,i,j,k,l in SequenceMatcher(None,before,after).get_opcodes() if tag!='equal']
    return bool(changes) and all(tag=='replace' and len(a)==len(b) and all(stem(x)==stem(y) for x,y in zip(a,b)) for tag,a,b in changes)
