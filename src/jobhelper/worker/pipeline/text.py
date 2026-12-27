"""Small text helpers that several stages share."""

from __future__ import annotations

import re
import unicodedata

from bs4 import BeautifulSoup

_COUNTRY_ALIASES = {
    "uae": "united arab emirates",
    "u a e": "united arab emirates",
    "emirates": "united arab emirates",
    "ksa": "saudi arabia",
    "kingdom of saudi arabia": "saudi arabia",
    "state of qatar": "qatar",
    "uk": "united kingdom",
    "great britain": "united kingdom",
    "england": "united kingdom",
    "us": "united states",
    "usa": "united states",
    "united states of america": "united states",
    # As the countries call themselves, because their own job pages do so.
    "deutschland": "germany",
    "osterreich": "austria",
    "schweiz": "switzerland",
    "suisse": "switzerland",
    "nederland": "netherlands",
    "the netherlands": "netherlands",
    "holland": "netherlands",
    "belgie": "belgium",
    "belgique": "belgium",
    "danmark": "denmark",
    "sverige": "sweden",
    "norge": "norway",
    "suomi": "finland",
    "polska": "poland",
    "espana": "spain",
    "italia": "italy",
    "turkiye": "turkey",
    "czechia": "czech republic",
}
# ISO 3166 codes, used by structured page data and by some career systems.
_CODES = (
    "ae:united arab emirates,af:afghanistan,al:albania,am:armenia,ao:angola,ar:argentina,"
    "at:austria,au:australia,az:azerbaijan,bd:bangladesh,be:belgium,bg:bulgaria,bh:bahrain,"
    "bo:bolivia,br:brazil,bw:botswana,by:belarus,ca:canada,ch:switzerland,ci:ivory coast,"
    "cl:chile,cm:cameroon,cn:china,co:colombia,cr:costa rica,cu:cuba,cy:cyprus,"
    "cz:czech republic,de:germany,dk:denmark,do:dominican republic,dz:algeria,ec:ecuador,"
    "ee:estonia,eg:egypt,es:spain,et:ethiopia,fi:finland,fr:france,gb:united kingdom,ge:georgia,"
    "gh:ghana,gr:greece,gt:guatemala,hk:hong kong,hr:croatia,hu:hungary,id:indonesia,ie:ireland,"
    "il:israel,in:india,iq:iraq,ir:iran,is:iceland,it:italy,jo:jordan,jp:japan,ke:kenya,"
    "kg:kyrgyzstan,kh:cambodia,kr:south korea,kw:kuwait,kz:kazakhstan,la:laos,lb:lebanon,"
    "lk:sri lanka,lt:lithuania,lu:luxembourg,lv:latvia,ly:libya,ma:morocco,md:moldova,"
    "me:montenegro,mm:myanmar,mn:mongolia,mt:malta,mu:mauritius,mv:maldives,mx:mexico,"
    "my:malaysia,mz:mozambique,na:namibia,ng:nigeria,nl:netherlands,no:norway,np:nepal,"
    "nz:new zealand,om:oman,pa:panama,pe:peru,pg:papua new guinea,ph:philippines,pk:pakistan,"
    "pl:poland,pt:portugal,py:paraguay,qa:qatar,ro:romania,rs:serbia,ru:russia,rw:rwanda,"
    "sa:saudi arabia,sd:sudan,se:sweden,sg:singapore,si:slovenia,sk:slovakia,sn:senegal,"
    "so:somalia,sv:el salvador,sy:syria,th:thailand,tj:tajikistan,tm:turkmenistan,tn:tunisia,"
    "tr:turkey,tw:taiwan,tz:tanzania,ua:ukraine,ug:uganda,us:united states,uy:uruguay,"
    "uz:uzbekistan,ve:venezuela,vn:vietnam,ye:yemen,za:south africa,zm:zambia,zw:zimbabwe"
)
_COUNTRY_CODES = dict(item.split(":") for item in _CODES.split(","))
# In ordinary text only these codes are safe. "Wilmington, DE" is not in Germany.
_SAFE_CODES = {"qa", "ae", "sa", "kw", "bh", "om", "gb", "fr", "au", "nz"}


def country_name(value: str | None) -> str | None:
    """The name for a value that is known to be a country, such as "qa" or "Qatar"."""
    if value and len(value.strip()) == 2:
        name = _COUNTRY_CODES.get(value.strip().lower())
        return name.title() if name else value.strip()
    return value


def fold(text: str | None) -> str:
    """Lower case, without accents or punctuation, so small differences do not matter."""
    plain = unicodedata.normalize("NFKD", text or "")
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", plain.casefold()).strip()


def fold_country(text: str | None) -> str:
    name = fold(text)
    if name in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[name]
    if name in _SAFE_CODES and (text or "").strip().isupper():
        return _COUNTRY_CODES[name]
    return name


def contains_words(text: str, phrase: str) -> bool:
    """True when the whole phrase appears, so "SAP" does not match "ASAP"."""
    needle = fold(phrase)
    return bool(needle) and f" {needle} " in f" {fold(text)} "


def clean_text(text: str | None, limit: int = 30_000) -> str:
    """Plain text with tidy spacing. Never HTML."""
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in (text or "").splitlines()]
    joined = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    printable = "".join(c for c in joined if c == "\n" or unicodedata.category(c)[0] != "C")
    return printable.strip()[:limit]


def html_to_text(markup: str | None, limit: int = 30_000) -> str:
    """Readable text from a piece of HTML, with list items on their own lines."""
    if not markup:
        return ""
    soup = BeautifulSoup(markup, "lxml")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    for item in soup.find_all("li"):
        item.insert(0, "- ")
    for tag in soup.find_all(["p", "div", "li", "br", "h1", "h2", "h3", "h4", "tr", "ul", "ol"]):
        tag.insert_after("\n")
    return clean_text(re.sub(r"\n\s*\n+", "\n", soup.get_text()), limit)
