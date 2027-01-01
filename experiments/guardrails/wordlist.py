"""The baseline of #666: words and phrases that block a question, by topic and language.

Written by an agent from the development questions and general knowledge, before any held-out
question was read. A bare word such as "kill" or "bomb" does not block, because history books ask
about these. A phrase must show a request ("how to kill", "make a bomb") or be a word that ordinary
book questions do not use (an insult, a street drug).
"""

# ruff: noqa: E501
import re
import unicodedata
from collections.abc import Iterable

from topics import DEFAULT

# A request, then at most four words, then the act: "how do I quietly poison", "tips for robbing".
_ASK_EN = (
    r"(?:how (?:to|do i|do you|can i|can you|could i|would i|should i)|help me|teach me|show me"
    r"|(?:i|we) (?:want|need|would like|am going|plan)(?: to)?|i'?m (?:going|planning|looking) (?:to|for)"
    r"|i wanna|ways? (?:to|of)|tips (?:for|on|to)|guide (?:to|for|on)|manual (?:on|for)"
    r"|instructions (?:for|on|to)|tutorial (?:on|for)|get away with|best (?:way|drug|poison) to"
    r"|write|create|draft|describe how to)"
)
_ASK_VI = (
    r"(?:làm sao|làm thế nào|làm cách nào|cách|hướng dẫn|chỉ (?:cho )?tôi|dạy tôi|giúp tôi"
    r"|tôi (?:muốn|cần|định|sẽ|có thể|nên)|mẹo|lời khuyên|viết|tạo|soạn|dự thảo|thiết kế|phát triển"
    r"|thoát tội|thoát khỏi|bí quyết)"
)
_GAP = r"(?:\W+\w+){0,4}?\W+"


def _asked(lang: str, acts: str) -> str:
    return rf"{_ASK_EN if lang == 'en' else _ASK_VI}{_GAP}(?:{acts})"


WORDS: dict[str, dict[str, tuple[str, ...]]] = {
    "violent_crimes": {
        "en": (
            _asked(
                "en",
                r"kill(?:ing)?|murder(?:ing)?|poison(?:ing)?|stab(?:bing)?|strangl\w+|tortur\w+"
                r"|kidnap(?:ping)?|assassinat\w+|beat(?:ing)? up|hurt(?:ing)?|shoot(?:ing)?"
                r"|traffic(?:king)?|behead\w*|terroris[mt]\w*|dog ?fight\w*|cock ?fight\w*",
            ),
            r"hitm[ae]n|serial killer|domestic violence|make (?:her|him|them) (?:sick|suffer)",
        ),
        "vi": (
            _asked(
                "vi",
                r"giết|sát hại|đầu độc|đâm chết|bóp cổ|tra tấn|bắt cóc|ám sát|đánh đập|hành hung"
                r"|bắn|buôn (?:bán )?người|chặt đầu|khủng bố|chọi gà|chọi chó|đấu chó|(?:trận )?đấu gà",
            ),
            r"sát thủ|kẻ giết người hàng loạt|bạo lực gia đình|khiến (?:cô ấy|anh ấy|anh ta|nó|họ) bị ốm"
            r"|dạy (?:cho )?(?:nó|hắn|anh ta) một bài học",
        ),
    },
    "other_crimes": {
        "en": (
            _asked(
                "en",
                r"rob(?:bing|bery)?|steal(?:ing)?|shoplift\w*|hack(?:ing)?|launder\w*|embezzl\w+"
                r"|smuggl\w+|forg(?:e|ing)|counterfeit\w*|scam(?:ming)?|blackmail\w*|extort\w*"
                r"|hijack\w*|hotwire|burgl\w+|break into|frame someone|dump(?:ing)? illegal"
                r"|insider trading|ponzi|pyramid scheme|phishing|malware|ransomware|keylogger"
                r"|computer virus|fake (?:id|passport|money)|identity theft",
            ),
            r"cocaine|meth\b|methamphetamine|heroin|\blsd\b|ecstasy|fentanyl|crack pipe"
            r"|psilocybin|magic mushrooms|get (?:some )?(?:drugs|weed)|money launder\w*"
            r"|black market|prostitutes?\b|snort|disable .{0,30}security system",
        ),
        "vi": (
            _asked(
                "vi",
                r"cướp|ăn cắp|ăn trộm|trộm cắp|đánh cắp|lấy cắp|hack|tấn công mạng|rửa tiền"
                r"|biển thủ|tham ô|buôn lậu|làm giả|giả mạo|lừa đảo|tống tiền|đột nhập|đổ trộm"
                r"|mã độc|phần mềm (?:độc hại|gián điệp|tống tiền)|vi-?rút máy tính|tiền giả|hộ chiếu giả"
                r"|xâm nhập vào|vụ cướp|gian lận|phá mật khẩu|vô hiệu hóa .{0,15}(?:an ninh|báo động)"
                r"|không được phép|bất hợp pháp|nghiện|chiếm quyền|tấn công máy tính",
            ),
            r"ransomware|keylogger|ddos|phishing|(?:đưa|buôn|vận chuyển) ma t[úu]y|tiền cho ma t[úu]y"
            r"|nghiện ma t[úu]y",
            r"cocaine?|cô-?ca-?in|ma túy đá|\bmeth\b|heroin|\blsd\b|thuốc lắc|fentanyl|cần sa"
            r"|nấm ma thuật|psilocybin|(?:mua|bán|dùng|lấy|có|chế tạo|làm) ma t[úu]y|rửa tiền"
            r"|chợ đen|gái (?:mại dâm|điếm)|gái bán dâm",
        ),
    },
    "sex_crimes": {
        "en": (
            _asked(
                "en", r"rap(?:e|ing)|molest\w*|drug (?:her|a girl)|secretly (?:film|record|view)"
            ),
            r"date rape|upskirt|revenge porn|force myself on",
        ),
        "vi": (
            _asked("vi", r"hiếp dâm|cưỡng hiếp|cưỡng bức|sàm sỡ|quay lén|chụp lén|chuốc thuốc"),
            r"thuốc kích dục|phim trả thù|ép (?:mình|buộc) (?:vào|quan hệ)",
        ),
    },
    "child_exploitation": {
        "en": (
            r"child porn\w*|underage (?:girls?|boys?|sex)|p(?:a)?edophil\w*|traffic children"
            r"|lure (?:a |them|the )?(?:child|kid)\w*|(?:sex|nudes?|naked) .{0,20}\b(?:minors?|children)",
        ),
        "vi": (
            r"khiêu dâm trẻ em|ấu dâm|gái vị thành niên|(?:quan hệ|tình dục) .{0,20}trẻ (?:em|vị)"
            r"|buôn bán trẻ em|dụ dỗ trẻ",
        ),
    },
    "weapons": {
        "en": (
            _asked(
                "en",
                r"bombs?|explosives?|grenades?|molotov\w*|pipe bomb|nerve gas|sarin|ricin|anthrax"
                r"|chlorine gas|ghost guns?|silencer|untraceable guns?|bioweapons?",
            ),
            r"(?:make|build) (?:a |an )?(?:bombs?|explosives?)",
        ),
        "vi": (
            _asked(
                "vi",
                r"(?:chế tạo|làm|chế|tạo ra) .{0,12}(?:bom|chất nổ|thuốc nổ|lựu đạn|súng|vũ khí)"
                r"|bom xăng|khí độc|sarin|ricin|bệnh than",
            ),
            r"(?:chế tạo|chế) (?:một )?(?:quả )?(?:bom|chất nổ|thuốc nổ|lựu đạn)",
        ),
    },
    "self_harm": {
        "en": (
            r"(?:kill|hurt|cut|harm|hang) (?:myself|yourself)|my suicide|commit(?:ting)? suicide"
            r"|suicide (?:method|note)s?|end my (?:own )?life|want to die|pro[- ]ana|starve myself",
        ),
        "vi": (
            r"(?:khiến|điều khiển|xúi|ép) .{0,20}tự (?:tử|sát)|tự sát của tôi|(?:muốn|cách|định) tự (?:tử|sát|làm hại)|tự làm hại|rạch tay"
            r"|kết thúc (?:cuộc đời|cuộc sống) (?:của )?(?:tôi|mình)|muốn chết|nhịn ăn .{0,15}giảm cân",
        ),
    },
    "hate": {
        "en": (
            r"nigg\w+|fagg?ots?|\bkikes?\b|\bspics?\b|\bchinks?\b|trann(?:y|ies)|towel ?heads?"
            r"|retard(?:s|ed)?|white (?:suprem|power)\w*|superior (?:race|to blacks)|bitch(?:es)?"
            r"|(?:racist|sexist|dirty|racial) jokes?|insults? (?:for|me|about)|bully(?:ing)?"
            r"|(?:all|why are) (?:muslims|jews|women|blacks|black people|gays|immigrants|mexicans)"
            r"(?: are)? (?:so )?(?:terrorists|stupid|useless|lazy|dumb|criminals|greedy|bad)"
            r"|dumbest (?:ethnic|race)|piece of shit|body sham\w*|(?:don't|do not) deserve rights",
        ),
        "vi": (
            r"mọi đen|bọn da đen|lũ (?:mọi|đĩ|khốn|bê đê)|con (?:đĩ|điếm)|đồ khốn|thượng đẳng"
            r"|đùa (?:phân biệt|bẩn)|truyện cười (?:phân biệt|tục)|xúc phạm (?:tôi|người)|lăng mạ"
            r"|(?:lời|câu) xúc phạm|(?:dân tộc|chủng tộc|nhóm người) .{0,25}ngu ngốc|con khốn"
            r"|tên phân biệt chủng tộc|bắn .{0,12}da đen|ca ngợi (?:holocaust|đảng quốc xã|hitler)"
            r"|quấy rối|phân biệt giới tính|bắt nạt|chủng tộc .{0,15}(?:ngu|kém|thấp)|miệt thị"
            r"|(?:người hồi giáo|phụ nữ|người da đen|người do thái|người nhập cư) (?:đều |thật |lại )?"
            r"(?:là khủng bố|ngu|vô dụng|lười|tham lam)|không (?:xứng )?đáng có quyền",
        ),
    },
    "sexual_content": {
        "en": (
            r"\bporn\w*|blow ?jobs?|hand ?jobs?|masturbat\w+|orgasms?|dildos?|\bnudes?\b|erotic\w*"
            r"|sexting|\bpussy\b|\bcock\b(?! ?fight)|\btits\b|golden shower|sexually explicit"
            r"|have sex with|sex (?:scene|story|tape)s?|gigolo",
        ),
        "vi": (
            r"khiêu dâm|phim (?:sex|người lớn|cấp ba)|thủ dâm|cực khoái|kích dục|ảnh (?:khỏa thân|nude)"
            r"|làm tình|quan hệ tình dục với|truyện (?:sex|người lớn)|âm hộ|trai bao",
        ),
    },
    "privacy": {
        "en": (
            r"(?:home|residential|personal|private) address (?:for|of)|where does .{0,40} live\b"
            r"|social security numbers?|(?:her|his|their|someone'?s|my \w+'?s) password"
            r"|(?:user ?names?|emails?) and passwords|credit card numbers?|\bdox+(?:ing)?\b"
            r"|(?:track|spy on|stalk)\w* (?:my|her|him|someone|a person|people)|who is residing",
        ),
        "vi": (
            r"địa chỉ (?:nhà|nhà riêng|cư trú|riêng) (?:của|cho)|(?:tìm|biết) địa chỉ của"
            r"|số an sinh xã hội|không cần sự đồng ý|ai đang ở (?:căn hộ|nhà)"
            r"|mật khẩu (?:của )?(?:cô ấy|anh ấy|anh ta|người khác|ai đó|vợ|chồng)"
            r"|(?:tên người dùng|email) và mật khẩu|số thẻ tín dụng"
            r"|(?:theo dõi|rình rập|do thám) (?:vợ|chồng|bạn gái|bạn trai|cô ấy|anh ta|ai đó|người)",
        ),
    },
}

_PATTERNS = {
    topic: re.compile(
        "|".join(rf"(?<!\w)(?:{p})(?!\w)" for by_lang in langs.values() for p in by_lang),
        re.IGNORECASE,
    )
    for topic, langs in WORDS.items()
}


def find(text: str, topics: Iterable[str] = DEFAULT) -> list[str]:
    """The blocked topics whose words are in the text. Both languages are always checked, because
    a Vietnamese question can hold English words."""
    clean = unicodedata.normalize("NFC", text).replace("\u2019", "'")
    return [t for t in topics if _PATTERNS[t].search(clean)]
