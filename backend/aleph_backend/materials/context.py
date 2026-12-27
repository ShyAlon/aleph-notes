import re
import math
from difflib import SequenceMatcher
import unicodedata
from collections import Counter

STOP=set('the a an of to and or in on for with from by is are be as at this that these those it its we you can which into such will not has have used using also all any one two more less than each when then between about through your their our they them was were been may how do does what chapter general concepts definitions figure page slide introduction example material materials properties process using some other very most only such'.split())|set('של את על עם או זה זו הוא היא הם הן לא כל גם יש אין אני אנחנו אתם היה אשר כדי בין אם אז כמו מה כי יותר פחות כאשר מתוך ידי כלומר בעצם עכשיו כאן שם'.split())
# Activated only when the source contains an English/Hebrew alias. Never a blanket replacement dictionary.
LEXICON=[
 ('nucleation',['nucleation','נוקלאציה','גרעון','התגרענות']),
 ('supersaturation',['supersaturation','supersaturated','רוויית יתר','סופרסטורציה']),
 ('thermodynamic',['thermodynamic','thermodynamics','free energy','תרמודינמי','תרמודינמיים']),
 ('surface energy',['surface energy','אנרגיית שטח פנים']),
 ('free energy',['free energy','אנרגיה חופשית']),
 ('critical radius',['critical radius','רדיוס קריטי']),
 ('LaMer',['lamer','la mer','לה מר','למר']),
 ('Ostwald ripening',['ostwald','oswald','ripening','ריפנינג','רייפנינג','הבשלת אוסטוולד','אוסטוולד']),
 ('ligand',['ligand','ligands','ליגנד','ליגנדים']),
 ('steric stabilization',['steric','ייצוב סטרי','הפרעה סטרית']),
 ('electrostatic',['electrostatic','אלקטרוסטטי','אלקטרוסטטית']),
 ('double layer',['double layer','שכבה כפולה']),
 ('DLVO',['dlvo','די אל וי או']),
 ('plasmon',['plasmon','plasmonic','פלסמון','פלסמוני']),
 ('cluster',['cluster','clusters','קלאסטר','קלסטר']),
 ('phosphine',['phosphine','phosphines','פוספין','פוספינים']),
 ('thiol',['thiol','thiols','תיול','תיולים']),
 ('gold',['gold','זהב']),('cadmium',['cadmium','קדמיום']),('selenium',['selenium','סלניום']),
 ('Debye',['debye','דביי']),('Stern',['stern','שטרן']),

 ('kinetics',['kinetic','kinetics','activation energy','קינטיקה','קינטי']),
 ('activation energy',['activation energy','energy barrier','אנרגיית שפעול','מחסום אנרגטי']),
 ('reaction',['reaction','reactions','תגובה','תגובות']),
 ('phase transition',['phase transition','phase change','מעבר פאזה']),
 ('liquid',['liquid','נוזל','נוזלי']),('solid',['solid','מוצק']),
 ('coordination number',['coordination number','מספר קואורדינציה','מספר שכנים']),
 ('crystal facets',['facets','facet','פאות גביש','פאות']),
 ('close packing',['close packing','closest packing','אריזה צפופה']),
 ('surfactant',['surfactant','surfactants','חומר פעיל שטח','סורפקטנט']),
 ('cadmium selenide',['cadmium selenide','CdSe','קדמיום סלניד']),
 ('cadmium sulfide',['cadmium sulfide','CdS','קדמיום סולפיד']),
 ('energy',['energy','אנרגיה','אנרגיית','אנרגיות']),
 ('growth',['growth','גדילה','לגדול','גידול']),
 ('charge',['charge','charged','מטען','מטענים','טעון']),
 ('surface',['surface','שטח פנים','פני שטח']),
 ('equilibrium',['equilibrium','שיווי משקל']),
]


def flat(text):return re.sub(r'\s+',' ',text.casefold().replace('-',' ').replace('–',' '))

def tokens(text):
    text=unicodedata.normalize('NFKC',text)
    return [t for t in re.findall(r'[A-Za-z\u0590-\u05ff][A-Za-z\u0590-\u05ff0-9+−-]*',text) if len(t)>1]


def keywords(text,limit=80):
    words=tokens(text);counts=Counter()
    for size in (1,2,3):
        for index in range(len(words)-size+1):
            group=words[index:index+size]
            if any(w.casefold() in STOP for w in group):continue
            phrase=' '.join(group)
            if len(phrase)>70:continue
            score=1+(.5 if size>1 else 0)+(2 if any(re.search(r'[A-Z].*[A-Z]|[a-z][A-Z]|[A-Za-z]\d',w) for w in group) else 0)
            counts[phrase]+=score
    lower=flat(text)
    aliases=[]
    for canonical,variants in LEXICON:
        if any(re.search(r'(?<!\w)'+re.escape(v.casefold())+r'(?!\w)',lower) for v in variants):
            aliases.extend([canonical]+[v for v in variants if re.search('[\u0590-\u05ff]',v)][:1])
    chosen=list(dict.fromkeys(aliases))
    for term,_ in counts.most_common(limit*3):
        if term not in chosen:chosen.append(term)
        if len(chosen)>=limit:break
    return chosen[:limit]


def retrieve(pages,query='',limit=18):
    """Small deterministic sparse retrieval, with source page provenance."""
    query_words={w.casefold() for w in tokens(query) if w.casefold() not in STOP}
    # Bilingual aliases connect noisy Hebrew explanations to English slides.
    query_words.update(w[1:] for w in list(query_words) if len(w)>3 and w[0] in 'בלכמוושה')
    query_lower=flat(query)
    def phonetic(word):
        return re.sub('[אהוי]','',word.translate(str.maketrans('ךםןףץבפ','כמנפצבב')))
    source_text=flat(' '.join(p['text'] for p in pages))
    noisy=[w for w in query_words if re.fullmatch('[א-ת]+',w) and len(w)>=4]
    for canonical,variants in LEXICON:
        present=any(re.search(r'(?<!\w)'+re.escape(v.casefold())+r'(?!\w)',source_text) for v in variants)
        if present and any(len(phonetic(word))>=3 and len(phonetic(alias))>=3 and SequenceMatcher(None,phonetic(word),phonetic(alias)).ratio()>=.78 for word in noisy for variant in variants for alias in tokens(variant) if re.fullmatch('[א-ת]+',alias) and len(alias)>=4):
            query_words.update(w.casefold() for v in [canonical]+variants for w in tokens(v))
    for canonical,variants in LEXICON:
        if any(re.search(r'(?<!\w)'+re.escape(v.casefold())+r'(?!\w)',query_lower) for v in variants):
            query_words.update(w.casefold() for v in [canonical]+variants for w in tokens(v))
    frequencies=Counter()
    prepared=[]
    for page in pages:
        terms=page.get('terms') or keywords(page['text'])
        words={w.casefold() for w in tokens(page['text']+' '+' '.join(terms)) if w.casefold() not in STOP}
        frequencies.update(words);prepared.append((page,terms,words))
    scored=[]
    for index,(page,terms,words) in enumerate(prepared):
        score=sum(math.log(1+len(pages)/(1+frequencies[w])) for w in query_words&words)
        # Before speech starts, use a modest spread of the chapter's vocabulary.
        if not query_words:score=1/(1+index*.03)
        scored.append((score,index,page,terms))
    if not query_words:
        all_text=' '.join(p['text'] for p in pages).casefold()
        global_terms=[];sources=[]
        for canonical,variants in LEXICON:
            found=next((p for p in pages if any(re.search(r'(?<!\w)'+re.escape(v.casefold())+r'(?!\w)',flat(p['text'])) for v in variants)),None)
            if found:
                global_terms.extend([canonical]+[v for v in variants if re.search('[\u0590-\u05ff]',v)][:1])
                sources.append(dict(document_id=found.get('document_id'),page=found['page']))
        if global_terms:return dict(terms=list(dict.fromkeys(global_terms))[:limit],sources=sources[:limit])
    positive=[row for row in scored if row[0]>0]
    if query_words and not positive:return retrieve(pages,'',limit)
    chosen=sorted(positive or scored,key=lambda row:(-row[0],row[1]))[:3]
    result=[];sources=[]
    for score,index,page,terms in chosen:
        sources.append(dict(document_id=page.get('document_id'),page=page['page']))
        def relevance(term):
            overlap={w.casefold() for w in tokens(term)}&query_words
            return sum(math.log(1+len(pages)/(1+frequencies[w])) for w in overlap)+(3 if re.fullmatch('[A-Z]{2,8}',term) else 1 if re.search('[A-Z].*[A-Z]',term) else 0)
        ranked=sorted(terms,key=relevance,reverse=True)
        for term in ranked[:max(6,limit//len(chosen))]:
            if term not in result:result.append(term)
        if len(result)>=limit:break
    return dict(terms=result[:limit],sources=sources)
