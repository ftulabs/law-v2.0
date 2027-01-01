"""The KINDS of law that normally carry each indicator's measure, and what a statute book calls them.

Why this exists (2027-01-01): search words are built from an indicator's own subject, so a run
finds the special law on that subject and misses the general one that carries the rule. A limit on
who may sit on a board stands in the companies law, an import ban in the customs law, a duty to
block content in the criminal or the media law; none of them has the indicator's words in its
name, and the name is all most portals search.

What is declared here is a legal concept ("the law on companies"), derived from the indicator's
definition, never a list of titles taken from one economy's answers. Each concept is written the
way statute books of that language title such a law, because it is looked up in the portal's own
list of titles (`backend/pipeline/law_kinds.py`).

Writing of a name list:  "a / b | c | reg: d"
    `|`     separates different laws: each part may bring one law
    `/`     separates other names of the same law: the best match wins
    `reg:`  an instrument under an Act (regulations, orders, government or ministry rules)

Malay is not listed: Malaysia's catalogue titles every Act in English as well. Timor-Leste's index
carries English and Portuguese titles, so both are tried there.
"""
from __future__ import annotations

KINDS: dict[str, dict[str, str]] = {
    # ── goods crossing the border ──────────────────────────────────────────────────────────
    "trade_remedies": {
        "en": "anti-dumping / countervailing duties | safeguards",
        "zh": "reg:反倾销条例 | reg:反补贴条例 | reg:保障措施条例",
        "mn": "демпингийн эсрэг",
        "th": "การตอบโต้การทุ่มตลาด | มาตรการปกป้องจากการนำเข้าสินค้าที่เพิ่มขึ้น",
        "ru": "О специальных защитных, антидемпинговых и компенсационных мерах при импорте товаров",
        "id": "reg:tindakan antidumping, tindakan imbalan, dan tindakan pengamanan perdagangan",
        "lo": "ການຕ້ານການຖົມຕະຫຼາດ", "pt": "antidumping",
    },
    "customs": {
        "en": "customs",
        "zh": "海关法", "mn": "гаалийн", "th": "ศุลกากร",
        "ru": "О таможенном регулировании", "id": "kepabeanan", "lo": "ພາສີ",
        "pt": "código aduaneiro / alfândegas",
    },
    "customs_tariff": {
        "en": "customs tariff / customs duties | reg:customs duties",
        "zh": "关税法", "mn": "гаалийн тариф, гаалийн татварын", "th": "พิกัดอัตราศุลกากร",
        "ru": "О таможенном тарифе", "id": "reg:impor barang kiriman", "lo": "ອັດຕາພາສີ",
        "pt": "direitos aduaneiros",
    },
    "foreign_trade": {
        "en": "imports exports / foreign trade / import export | "
              "reg:customs prohibited imports / customs prohibition imports | "
              "reg:customs prohibited exports / customs prohibition exports | "
              "reg:regulation imports exports",
        "zh": "对外贸易法 | reg:货物进出口管理条例 | reg:技术进出口管理条例",
        "mn": "гадаад худалдааны | reg:хилээр нэвтрүүлэхийг хориглосон барааны",
        "th": "การส่งออกไปนอกและการนำเข้ามาในราชอาณาจักรซึ่งสินค้า",
        "ru": "Об основах государственного регулирования внешнеторговой деятельности",
        "id": "perdagangan | reg:kebijakan dan pengaturan impor / ketentuan umum di bidang impor | "
              "reg:kebijakan dan pengaturan ekspor / ketentuan umum di bidang ekspor | "
              "reg:angka pengenal importir",
        "lo": "ການນໍາເຂົ້າ ແລະ ສົ່ງອອກສິນຄ້າ", "pt": "comércio externo / importação e exportação",
    },
    "export_control": {
        "en": "export control / strategic goods / strategic trade / defence trade controls | "
              "reg:strategic goods control",
        "zh": "出口管制法 | reg:两用物项出口管制条例",
        "mn": "давхар хэрэглээний бараа",
        "th": "การควบคุมสินค้าที่เกี่ยวกับการแพร่ขยายอาวุธที่มีอานุภาพทำลายล้างสูง",
        "ru": "Об экспортном контроле", "id": "reg:ekspor barang yang dibatasi",
        "lo": "ການຄວບຄຸມການສົ່ງອອກ", "pt": "controlo de exportações",
    },
    # ── the State as buyer and owner ───────────────────────────────────────────────────────
    "procurement": {
        "en": "government procurement / public procurement / government contracts | "
              "reg:government procurement | reg:government procurement application",
        "zh": "政府采购法 | 招标投标法 | reg:政府采购法实施条例",
        "mn": "төрийн болон орон нутгийн өмчийн хөрөнгөөр бараа, ажил, үйлчилгээ худалдан авах",
        "th": "การจัดซื้อจัดจ้างและการบริหารพัสดุภาครัฐ",
        "ru": "О контрактной системе в сфере закупок товаров, работ, услуг | "
              "О закупках товаров, работ, услуг отдельными видами юридических лиц",
        "id": "reg:pengadaan barang/jasa pemerintah", "lo": "ການຈັດຊື້ຈັດຈ້າງດ້ວຍທຶນຂອງລັດ",
        "pt": "aprovisionamento",
    },
    "public_finance": {
        "en": "public governance performance accountability / financial procedure / "
              "financial management / public finance | "
              "reg:public governance performance accountability",
        "zh": "预算法", "mn": "төсвийн", "th": "วิธีการงบประมาณ", "ru": "Бюджетный кодекс",
        "id": "keuangan negara", "lo": "ງົບປະມານແຫ່ງລັດ", "pt": "orçamento e gestão financeira",
    },
    "small_business": {
        "en": "micro small medium enterprises / small medium enterprises / small business",
        "zh": "中小企业促进法", "mn": "жижиг, дунд үйлдвэр, үйлчилгээг дэмжих",
        "th": "ส่งเสริมวิสาหกิจขนาดกลางและขนาดย่อม",
        "ru": "О развитии малого и среднего предпринимательства",
        "id": "usaha mikro, kecil, dan menengah", "lo": "ວິສາຫະກິດຂະໜາດນ້ອຍ ແລະ ກາງ",
        "pt": "pequenas e médias empresas",
    },
    "state_enterprises": {
        "en": "state owned enterprises / government companies",
        "zh": "企业国有资产法", "mn": "төрийн болон орон нутгийн өмчийн", "th": "ทุนรัฐวิสาหกิจ",
        "ru": "О государственных и муниципальных унитарных предприятиях | "
              "О приватизации государственного и муниципального имущества",
        "id": "badan usaha milik negara", "lo": "ວິສາຫະກິດລັດ", "pt": "empresas públicas",
    },
    "industrial_policy": {
        "en": "industrial development / industrial coordination / industries development / jobs",
        "zh": "科学技术进步法", "mn": "үйлдвэрлэлийг дэмжих", "th": "โรงงาน",
        "ru": "О промышленной политике",
        "id": "perindustrian | reg:tingkat komponen dalam negeri | "
              "reg:pemberdayaan industri | reg:penggunaan produk dalam negeri",
        "lo": "ອຸດສາຫະກຳປຸງແຕ່ງ", "pt": "indústria",
    },
    # ── doing business ─────────────────────────────────────────────────────────────────────
    "foreign_investment": {
        "en": "foreign investment / foreign acquisitions takeovers / significant investments review / "
              "investment promotion",
        "zh": "外商投资法 | reg:外商投资法实施条例 | reg:外商投资电信企业管理规定",
        "mn": "хөрөнгө оруулалтын", "th": "การประกอบธุรกิจของคนต่างด้าว | ส่งเสริมการลงทุน",
        "ru": "Об иностранных инвестициях | "
              "О порядке осуществления иностранных инвестиций в хозяйственные общества, имеющие "
              "стратегическое значение",
        "id": "penanaman modal | reg:bidang usaha penanaman modal", "lo": "ການສົ່ງເສີມການລົງທຶນ",
        "pt": "investimento privado / investimento externo / investimento",
    },
    "companies": {
        "en": "companies / corporations",
        "zh": "公司法", "mn": "компанийн", "th": "บริษัทมหาชนจำกัด",
        "ru": "Об обществах с ограниченной ответственностью | Об акционерных обществах",
        "id": "perseroan terbatas", "lo": "ວິສາຫະກິດ", "pt": "sociedades comerciais",
    },
    "business_registration": {
        "en": "business names registration / registration of businesses / business names | "
              "new tax system business number",
        "zh": "reg:市场主体登记管理条例", "mn": "хуулийн этгээдийн улсын бүртгэлийн",
        "th": "ทะเบียนพาณิชย์", "ru": "О государственной регистрации юридических лиц",
        "id": "wajib daftar perusahaan", "lo": "ທະບຽນວິສາຫະກິດ", "pt": "registo comercial",
    },
    "permits": {
        "en": "business licensing / licensing",
        "zh": "行政许可法", "mn": "зөвшөөрлийн / аж ахуйн үйл ажиллагааны тусгай зөвшөөрлийн",
        "th": "การอำนวยความสะดวกในการพิจารณาอนุญาตของทางราชการ",
        "ru": "О лицензировании отдельных видов деятельности",
        "id": "cipta kerja | reg:penyelenggaraan perizinan berusaha berbasis risiko",
        "lo": "ໃບອະນຸຍາດດຳເນີນທຸລະກິດ", "pt": "licenciamento",
    },
    "competition": {
        "en": "competition consumer / competition",
        "zh": "反垄断法 | 反不正当竞争法", "mn": "өрсөлдөөний", "th": "การแข่งขันทางการค้า",
        "ru": "О защите конкуренции",
        "id": "larangan praktek monopoli dan persaingan usaha tidak sehat", "lo": "ການແຂ່ງຂັນ",
        "pt": "concorrência",
    },
    "labour": {
        "en": "employment / fair work / labour",
        "zh": "劳动法 | 劳动合同法", "mn": "хөдөлмөрийн", "th": "คุ้มครองแรงงาน",
        "ru": "Трудовой кодекс", "id": "ketenagakerjaan", "lo": "ແຮງງານ",
        "pt": "código do trabalho / trabalho",
    },
    "domestic_trade": {
        "en": "control of supplies / retail trade",
        "mn": "дотоодын худалдааны", "th": "ขายตรงและตลาดแบบตรง",
        "ru": "Об основах государственного регулирования торговой деятельности",
        "id": "perdagangan | reg:penyelenggaraan bidang perdagangan", "lo": "ການຄ້າ",
        "pt": "atividades comerciais",
    },
    # ── intellectual property and courts ───────────────────────────────────────────────────
    "patents": {
        "en": "patents | reg:patents",
        "zh": "专利法 | reg:专利法实施细则", "mn": "патентын", "th": "สิทธิบัตร",
        "ru": "Гражданский кодекс часть четвертая | О патентных поверенных", "id": "paten",
        "lo": "ຊັບສິນທາງປັນຍາ", "pt": "patentes / propriedade industrial",
    },
    "copyright": {
        "en": "copyright | reg:copyright",
        "zh": "著作权法 | reg:信息网络传播权保护条例 | reg:著作权法实施条例",
        "mn": "зохиогчийн эрхийн", "th": "ลิขสิทธิ์",
        "ru": "Гражданский кодекс часть четвертая", "id": "hak cipta", "lo": "ຊັບສິນທາງປັນຍາ",
        "pt": "direitos de autor / direito de autor",
    },
    "trade_secrets": {
        "en": "trade secrets / protection of undisclosed information",
        "zh": "反不正当竞争法", "mn": "байгууллагын нууцын", "th": "ความลับทางการค้า",
        "ru": "О коммерческой тайне", "id": "rahasia dagang", "lo": "ຄວາມລັບທາງການຄ້າ",
        "pt": "segredos comerciais",
    },
    "other_ip": {
        "en": "trade marks / trademarks | designs / registered designs | "
              "layout-designs integrated circuits / circuit layouts",
        "zh": "商标法 | reg:集成电路布图设计保护条例",
        "mn": "барааны тэмдэг, газар зүйн заалтын",
        "th": "เครื่องหมายการค้า | คุ้มครองแบบผังภูมิของวงจรรวม",
        "ru": "Гражданский кодекс часть четвертая",
        "id": "merek dan indikasi geografis | desain tata letak sirkuit terpadu",
        "lo": "ຊັບສິນທາງປັນຍາ", "pt": "marcas",
    },
    "civil_law": {
        "en": "contract / contracts / civil law / civil code",
        "zh": "民法典", "mn": "иргэний хууль", "th": "ประมวลกฎหมายแพ่งและพาณิชย์",
        "ru": "Гражданский кодекс часть первая", "id": "hukum perdata",
        "lo": "ປະມວນກົດໝາຍແພ່ງ", "pt": "código civil",
    },
    "criminal_law": {
        "en": "penal code / nyaya sanhita / criminal code | crimes / computer misuse / computer crimes",
        "zh": "刑法", "mn": "эрүүгийн хууль", "th": "ประมวลกฎหมายอาญา", "ru": "Уголовный кодекс",
        "id": "kitab undang-undang hukum pidana", "lo": "ປະມວນກົດໝາຍອາຍາ", "pt": "código penal",
    },
    "civil_procedure": {
        "en": "civil procedure / supreme court of judicature / courts of judicature / federal court | "
              "intellectual property dispute / specific relief | reg:rules of court",
        "zh": "民事诉讼法", "mn": "иргэний хэрэг шүүхэд хянан шийдвэрлэх",
        "th": "จัดตั้งศาลทรัพย์สินทางปัญญาและการค้าระหว่างประเทศ | วิธีพิจารณาความแพ่ง",
        "ru": "Гражданский процессуальный кодекс | Арбитражный процессуальный кодекс",
        "id": "hukum acara perdata", "lo": "ການດຳເນີນຄະດີແພ່ງ",
        "pt": "código de processo civil",
    },
    "criminal_procedure": {
        "en": "nagarik suraksha sanhita / criminal procedure",
        "zh": "刑事诉讼法", "mn": "эрүүгийн хэрэг хянан шийдвэрлэх", "th": "วิธีพิจารณาความอาญา",
        "ru": "Уголовно-процессуальный кодекс", "id": "hukum acara pidana",
        "lo": "ການດຳເນີນຄະດີອາຍາ", "pt": "código de processo penal",
    },
    "administrative_offences": {
        "zh": "行政处罚法", "mn": "зөрчлийн",
        "ru": "Кодекс об административных правонарушениях", "th": "ว่าด้วยการปรับเป็นพินัย",
    },
    # ── security of the State ──────────────────────────────────────────────────────────────
    "official_secrets": {
        "en": "official secrets",
        "zh": "保守国家秘密法", "mn": "төрийн болон албаны нууцын", "th": "ข้อมูลข่าวสารของราชการ",
        "ru": "О государственной тайне", "id": "keterbukaan informasi publik",
        "lo": "ຄວາມລັບຂອງລັດ", "pt": "segredo de estado",
    },
    "public_information": {
        "en": "freedom of information / right to information / public information",
        "zh": "reg:政府信息公开条例", "mn": "нийтийн мэдээллийн ил тод байдлын",
        "th": "ข้อมูลข่าวสารของราชการ",
        "ru": "Об обеспечении доступа к информации о деятельности государственных органов",
        "id": "keterbukaan informasi publik", "pt": "acesso à informação",
    },
    "national_security": {
        "en": "internal security / national security / intelligence services | "
              "critical infrastructure",
        "zh": "国家安全法",
        "mn": "үндэсний аюулгүй байдлын | reg:үндэсний аюулгүй байдлын үзэл баримтлал",
        "th": "การรักษาความมั่นคงภายในราชอาณาจักร",
        "ru": "О безопасности | О мерах воздействия на лиц, причастных к нарушениям прав граждан",
        "id": "intelijen negara", "lo": "ຄວາມປອດໄພແຫ່ງຊາດ", "pt": "segurança nacional",
    },
    "counter_terrorism": {
        "en": "sedition / unlawful activities prevention | "
              "terrorism suppression financing / prevention terrorism / terrorism",
        "zh": "反恐怖主义法", "mn": "терроризмтой тэмцэх / мөнгө угаах болон терроризмыг санхүүжүүлэхтэй тэмцэх",
        "th": "การป้องกันและปราบปรามการสนับสนุนทางการเงินแก่การก่อการร้าย",
        "ru": "О противодействии терроризму | О противодействии экстремистской деятельности",
        "id": "pemberantasan tindak pidana terorisme", "lo": "ການຕ້ານການກໍ່ການຮ້າຍ",
        "pt": "terrorismo",
    },
    "interception": {
        "en": "telecommunications interception access / interception / telegraph",
        "zh": "国家情报法", "mn": "гүйцэтгэх ажлын",
        "th": "การสอบสวนคดีพิเศษ",
        "ru": "Об оперативно-розыскной деятельности", "id": "intelijen negara",
    },
    "cybersecurity": {
        "en": "cybersecurity / cyber security",
        "zh": "网络安全法 | reg:关键信息基础设施安全保护条例 | reg:网络数据安全管理条例",
        "mn": "кибер аюулгүй байдлын", "th": "การรักษาความมั่นคงปลอดภัยไซเบอร์",
        "ru": "О безопасности критической информационной инфраструктуры",
        "id": "reg:keamanan siber", "lo": "ຄວາມປອດໄພໄຊເບີ", "pt": "cibersegurança",
    },
    "cryptography": {
        "en": "cryptography / encryption / signals directorate",
        "zh": "密码法 | reg:商用密码管理条例",
        "ru": "О Федеральной службе безопасности", "id": "reg:persandian",
        "th": "การรักษาความมั่นคงปลอดภัยไซเบอร์", "mn": "кибер аюулгүй байдлын",
    },
    # ── networks and content ───────────────────────────────────────────────────────────────
    "telecom": {
        "en": "telecommunications / communications multimedia / telecommunication / telegraph",
        "zh": "reg:电信条例 | reg:电信业务经营许可管理办法 | reg:外商投资电信企业管理规定",
        "mn": "харилцаа холбооны", "th": "การประกอบกิจการโทรคมนาคม", "ru": "О связи",
        "id": "telekomunikasi | reg:penyelenggaraan telekomunikasi", "lo": "ໂທລະຄົມມະນາຄົມ",
        "pt": "telecomunicações",
    },
    "radio": {
        "en": "radiocommunications / wireless telegraphy | reg:telecommunications radio-communication",
        "zh": "reg:无线电管理条例", "mn": "радио долгионы", "th": "วิทยุคมนาคม",
        "id": "reg:penggunaan spektrum frekuensi radio", "lo": "ຄື້ນຄວາມຖີ່ວິທະຍຸ",
        "pt": "radiocomunicações",
    },
    "telecom_equipment": {
        "en": "reg:telecommunications dealers / telecommunications labelling / technical standards",
        "id": "reg:sertifikasi alat telekomunikasi dan/atau perangkat telekomunikasi",
        "th": "เครื่องโทรคมนาคมและอุปกรณ์",
        "zh": "reg:电信设备进网管理办法",
    },
    "telecom_regulator": {
        "en": "communications media authority / communications multimedia commission / "
              "media development authority / telecom regulatory authority",
        "th": "องค์กรจัดสรรคลื่นความถี่และกำกับการประกอบกิจการวิทยุกระจายเสียง วิทยุโทรทัศน์ "
              "และกิจการโทรคมนาคม",
        "pt": "autoridade nacional de comunicações",
    },
    "broadcasting": {
        "en": "broadcasting services / broadcasting / cable television networks | "
              "reg:broadcasting class licence / broadcasting services online content",
        "zh": "reg:广播电视管理条例", "mn": "өргөн нэвтрүүлгийн",
        "th": "การประกอบกิจการกระจายเสียงและกิจการโทรทัศน์", "id": "penyiaran",
        "lo": "ວິທະຍຸກະຈາຍສຽງ", "pt": "televisão / radiodifusão",
    },
    "mass_media": {
        "en": "newspaper printing presses / printing presses publications / media",
        "zh": "reg:出版管理条例", "mn": "хэвлэл мэдээллийн эрх чөлөөний", "th": "จดแจ้งการพิมพ์",
        "ru": "О средствах массовой информации", "id": "pers", "lo": "ສື່ມວນຊົນ",
        "pt": "comunicação social",
    },
    "film": {
        "en": "films / film censorship / cinematograph / classification publications films computer games",
        "zh": "电影产业促进法 | reg:电影管理条例", "mn": "кино урлагийг дэмжих",
        "th": "ภาพยนตร์และวีดิทัศน์", "ru": "О государственной поддержке кинематографии",
        "id": "perfilman", "lo": "ຮູບເງົາ", "pt": "cinema",
    },
    "information_technology": {
        "en": "information technology / online criminal harms / online falsehoods manipulation | "
              "computer misuse / computer crimes",
        "zh": "reg:互联网信息服务管理办法 | reg:计算机信息网络国际联网管理暂行规定",
        "mn": "нийтийн мэдээллийн ил тод байдлын | нийгмийн сүлжээнд хүний эрхийг хамгаалах",
        "th": "การกระทำความผิดเกี่ยวกับคอมพิวเตอร์",
        "ru": "Об информации, информационных технологиях и о защите информации | "
              "О деятельности иностранных лиц в информационно-телекоммуникационной сети",
        "id": "informasi dan transaksi elektronik | "
              "reg:penyelenggaraan sistem dan transaksi elektronik | "
              "reg:penyelenggara sistem elektronik lingkup privat",
        "lo": "ອາຊະຍາກຳທາງລະບົບຄອມພິວເຕີ", "pt": "tecnologias de informação",
    },
    "online_safety": {
        "en": "online safety / online criminal harms",
        "zh": "reg:未成年人网络保护条例", "ru": "О защите детей от информации, причиняющей вред",
        "id": "pornografi",
    },
    "child_protection": {
        "en": "child protection / protection of children / children young persons / child",
        "zh": "未成年人保护法", "mn": "хүүхэд хамгааллын", "th": "คุ้มครองเด็ก",
        "ru": "О защите детей от информации, причиняющей вред", "id": "perlindungan anak",
        "lo": "ການປົກປ້ອງສິດ ແລະ ຜົນປະໂຫຍດຂອງເດັກ", "pt": "proteção de crianças",
    },
    "gambling": {
        "en": "gambling control / interactive gambling / remote gambling / gambling / "
              "common gaming houses / betting",
        "th": "การพนัน", "ru": "О государственном регулировании деятельности по организации и "
                              "проведению азартных игр",
        "id": "penertiban perjudian", "mn": "төлбөрт таавар, бооцоот тоглоом", "pt": "jogos",
    },
    "advertising": {
        "en": "indecent advertisements / advertisements / advertising",
        "zh": "广告法", "mn": "зар сурталчилгааны", "ru": "О рекламе",
        "th": "ขายตรงและตลาดแบบตรง", "lo": "ການໂຄສະນາ", "pt": "publicidade",
    },
    "tobacco_alcohol": {
        "en": "tobacco advertising prohibition / tobacco advertisements / tobacco products / tobacco",
        "zh": "烟草专卖法", "mn": "тамхины хяналтын | согтууруулах ундааны эргэлтэд хяналт тавих",
        "th": "ควบคุมผลิตภัณฑ์ยาสูบ | ควบคุมเครื่องดื่มแอลกอฮอล์",
        "ru": "Об охране здоровья граждан от воздействия окружающего табачного дыма",
        "id": "kesehatan", "lo": "ການຄວບຄຸມຢາສູບ", "pt": "tabaco",
    },
    "language": {
        "en": "national language / official languages",
        "zh": "国家通用语言文字法", "mn": "монгол хэлний", "ru": "О государственном языке",
        "id": "bendera, bahasa, dan lambang negara",
    },
    "data_protection": {
        "en": "personal data protection / privacy / digital personal data protection",
        "zh": "个人信息保护法 | 数据安全法", "mn": "хүний хувийн мэдээлэл",
        "th": "คุ้มครองข้อมูลส่วนบุคคล", "ru": "О персональных данных",
        "id": "pelindungan data pribadi", "lo": "ການປົກປ້ອງຂໍ້ມູນເອເລັກໂຕຣນິກ",
        "pt": "proteção de dados pessoais",
    },
    # ── goods and their standards ──────────────────────────────────────────────────────────
    "standards": {
        "en": "bureau of standards / standards of / enterprise singapore board / standards / "
              "national measurement | reg:conformity assessment",
        "zh": "标准化法 | reg:认证认可条例 | reg:标准化法实施条例",
        "mn": "стандартчилал, техникийн зохицуулалт, тохирлын үнэлгээний итгэмжлэлийн",
        "th": "มาตรฐานผลิตภัณฑ์อุตสาหกรรม | การมาตรฐานแห่งชาติ",
        "ru": "О стандартизации | О техническом регулировании",
        "id": "standardisasi dan penilaian kesesuaian | "
              "reg:sistem standardisasi dan penilaian kesesuaian nasional",
        "lo": "ມາດຕະຖານ", "pt": "normalização",
    },
    "product_safety": {
        "en": "consumer product safety / electricity supply / electricity | "
              "reg:consumer protection consumer goods safety / electricity / electrical safety",
        "zh": "产品质量法", "mn": "бүтээгдэхүүний аюулгүй байдлын",
        "ru": "О техническом регулировании", "id": "reg:pemberlakuan standar nasional indonesia",
        "pt": "segurança dos produtos",
    },
    "energy_efficiency": {
        "en": "greenhouse energy minimum standards / energy conservation / energy efficiency",
        "zh": "节约能源法", "mn": "эрчим хүч хэмнэлтийн", "th": "การส่งเสริมการอนุรักษ์พลังงาน",
        "ru": "Об энергосбережении и о повышении энергетической эффективности",
        "id": "reg:konservasi energi",
    },
    "trade_descriptions": {
        "en": "trade descriptions | reg:commerce trade descriptions / trade descriptions",
        "id": "reg:pencantuman label dalam bahasa indonesia",
    },
    # ── trade and payment online ───────────────────────────────────────────────────────────
    "consumer_protection": {
        "en": "consumer protection fair trading / consumer protection / competition consumer | "
              "reg:consumer protection e-commerce / consumer protection electronic trade",
        "zh": "消费者权益保护法 | reg:消费者权益保护法实施条例",
        "mn": "хэрэглэгчийн эрхийг хамгаалах", "th": "คุ้มครองผู้บริโภค",
        "ru": "О защите прав потребителей", "id": "perlindungan konsumen",
        "lo": "ການປົກປ້ອງຜູ້ຊົມໃຊ້", "pt": "proteção ao consumidor / defesa do consumidor",
    },
    "electronic_commerce": {
        "en": "electronic transactions / electronic commerce / information technology",
        "zh": "电子商务法 | 电子签名法", "mn": "цахим худалдааны / цахим гарын үсгийн",
        "th": "ธุรกรรมทางอิเล็กทรอนิกส์", "ru": "Об электронной подписи",
        "id": "informasi dan transaksi elektronik | reg:perdagangan melalui sistem elektronik | "
              "reg:penyelenggaraan sistem dan transaksi elektronik",
        "lo": "ທຸລະກຳທາງເອເລັກໂຕຣນິກ | ລາຍເຊັນເອເລັກໂຕຣນິກ", "pt": "comércio eletrónico",
    },
    "payments": {
        "en": "payment services / payment systems / payment settlement systems / financial services",
        "zh": "reg:非银行支付机构监督管理条例", "mn": "үндэсний төлбөрийн системийн",
        "th": "ระบบการชำระเงิน", "ru": "О национальной платежной системе",
        "id": "reg:penyedia jasa pembayaran | reg:uang elektronik", "lo": "ລະບົບການຊໍາລະສະສາງ",
        "pt": "sistema de pagamentos",
    },
    "banking": {
        "en": "banking / financial services", "zh": "商业银行法 | 中国人民银行法", "mn": "банкны",
        "th": "ธุรกิจสถาบันการเงิน", "ru": "О банках и банковской деятельности", "id": "perbankan",
        "lo": "ທະນາຄານທຸລະກິດ", "pt": "atividade bancária",
    },
    "foreign_exchange": {
        "en": "foreign exchange management / exchange control / financial services",
        "zh": "reg:外汇管理条例", "mn": "валютын зохицуулалтын", "th": "ควบคุมการแลกเปลี่ยนเงิน",
        "ru": "О валютном регулировании и валютном контроле",
        "id": "mata uang | reg:kewajiban penggunaan rupiah",
        "lo": "ການຄຸ້ມຄອງເງິນຕາຕ່າງປະເທດ", "pt": "regime cambial",
    },
    "indirect_tax": {
        "en": "goods services tax / new tax system goods services tax / "
              "integrated goods services tax / service tax | sales tax",
        "zh": "增值税法", "mn": "нэмэгдсэн өртгийн албан татварын", "th": "ประมวลรัษฎากร",
        "ru": "Налоговый кодекс",
        "id": "pajak pertambahan nilai barang dan jasa | "
              "ketentuan umum dan tata cara perpajakan | "
              "reg:pajak pertambahan nilai perdagangan melalui sistem elektronik",
        "lo": "ອາກອນມູນຄ່າເພີ່ມ", "pt": "lei tributária",
    },
    "postal": {
        "en": "postal services / postal corporation / post office",
        "zh": "邮政法 | reg:快递暂行条例", "mn": "шуудангийн", "th": "ไปรษณีย์",
        "ru": "О почтовой связи", "id": "pos", "lo": "ໄປສະນີ", "pt": "serviços postais",
    },
    "domain_names": {
        "zh": "reg:互联网域名管理办法", "id": "reg:pengelolaan nama domain",
        "ru": "Об информации, информационных технологиях и о защите информации",
        "th": "ชื่อโดเมน", "pt": "nomes de domínio",
    },
}

#: Internal indicator id -> kinds, the most general carrier of the measure first.
INDICATOR_KINDS: dict[str, tuple[str, ...]] = {
    "1.4": ("trade_remedies", "customs_tariff"),
    # An investment law is where equal treatment in public buying is promised or refused.
    # A supplier is shut out for security in a security law.
    "2.1": ("procurement", "public_finance", "foreign_investment", "national_security"),
    # Source code and technical data are asked of a supplier in the rules on electronic systems.
    "2.2": ("procurement", "official_secrets", "trade_secrets", "information_technology"),
    "2.3": ("procurement", "small_business", "industrial_policy", "public_finance"),
    "3.1": ("foreign_investment", "companies", "broadcasting", "mass_media", "telecom",
            "state_enterprises"),
    "3.2": ("foreign_investment", "companies", "broadcasting", "film"),
    "3.3": ("companies", "foreign_investment", "broadcasting", "mass_media", "banking"),
    "3.4": ("foreign_investment", "competition", "national_security", "companies"),
    "3.5": ("companies", "foreign_investment", "business_registration", "telecom", "permits",
            "information_technology"),
    "4.01": ("patents", "official_secrets"),
    # Where no Act is named after trade secrets, general Acts carry them: an officer may not use
    # what he learned in office (company law), and an authority may not release what a business
    # gave it in confidence (freedom of information).
    "4.1": ("trade_secrets", "competition", "companies", "public_information", "civil_law",
            "labour", "criminal_law"),
    "4.2": ("patents", "civil_procedure", "customs"),
    "4.3": ("patents", "competition"),
    "4.5": ("copyright",),
    "4.6": ("copyright", "civil_procedure", "criminal_law", "electronic_commerce",
            "information_technology"),
    "4.9": ("permits", "cybersecurity", "cryptography", "information_technology", "competition",
            "official_secrets", "national_security", "criminal_procedure"),
    "5.1": ("telecom", "telecom_regulator"),
    "5.2": ("telecom", "foreign_investment", "companies"),
    "5.3": ("state_enterprises", "telecom"),
    "5.4": ("telecom", "competition"),
    "5.5": ("telecom", "permits", "radio"),
    "5.7": ("telecom_regulator", "telecom", "radio"),
    "P6-I1": ("data_protection", "cybersecurity", "official_secrets"),
    "P6-I2": ("companies", "data_protection", "indirect_tax", "telecom", "cybersecurity"),
    "P6-I3": ("telecom", "gambling", "information_technology", "cybersecurity"),
    "P6-I4": ("data_protection", "cybersecurity"),
    "P7-I1": ("data_protection",),
    "P7-I2": ("cybersecurity",),
    "P7-I3": ("companies", "indirect_tax", "telecom", "banking"),
    "P7-I4": ("data_protection", "cybersecurity"),
    "P7-I5": ("criminal_procedure", "interception", "telecom", "national_security"),
    "8.1": ("copyright", "information_technology", "electronic_commerce"),
    "8.2": ("information_technology", "electronic_commerce", "telecom", "online_safety",
            "broadcasting", "civil_law"),
    "8.3": ("telecom", "information_technology", "counter_terrorism", "cybersecurity",
            "mass_media"),
    "8.4": ("information_technology", "online_safety", "criminal_law", "counter_terrorism",
            "child_protection", "broadcasting", "telecom", "mass_media", "copyright"),
    "9.1": ("information_technology", "online_safety", "telecom", "gambling",
            "counter_terrorism", "mass_media", "broadcasting", "criminal_law",
            "child_protection", "national_security", "copyright",
            "administrative_offences"),
    "9.3": ("advertising", "consumer_protection", "tobacco_alcohol", "broadcasting",
            "mass_media", "language", "competition"),
    "9.4": ("telecom", "broadcasting", "mass_media", "film", "information_technology",
            "permits", "online_safety"),
    "10.1": ("customs", "foreign_trade", "telecom", "radio", "electronic_commerce"),
    "10.2": ("foreign_trade", "customs", "telecom", "radio", "telecom_equipment",
             "trade_descriptions", "customs_tariff", "energy_efficiency"),
    "10.3": ("broadcasting", "industrial_policy", "film", "telecom"),
    "10.4": ("export_control", "foreign_trade", "customs", "cryptography"),
    "11.1": ("standards", "telecom"),
    "11.2": ("standards", "product_safety", "telecom", "radio", "telecom_equipment",
             "energy_efficiency"),
    "11.3": ("standards", "telecom", "telecom_equipment", "cybersecurity", "product_safety",
             "foreign_trade"),
    "11.4": ("cryptography", "cybersecurity", "electronic_commerce", "national_security",
             "permits", "information_technology"),
    "12.01": ("foreign_investment", "domestic_trade", "electronic_commerce"),
    "12.2": ("postal", "customs", "electronic_commerce", "domestic_trade", "tobacco_alcohol"),
    "12.3": ("electronic_commerce", "domestic_trade", "business_registration", "permits",
             "consumer_protection", "companies"),
    "12.4.1": ("payments", "foreign_exchange"),
    "12.4.2": ("foreign_exchange", "payments"),
    "12.4.3": ("payments", "banking"),
    "12.4.4": ("payments", "banking"),
    "12.4.5": ("payments", "foreign_exchange"),
    "12.4.6": ("payments", "banking"),
    "12.4.7": ("payments", "electronic_commerce"),
    "12.5": ("customs", "customs_tariff", "indirect_tax"),
    "12.6": ("customs", "customs_tariff", "indirect_tax"),
    "12.7": ("domain_names", "telecom", "electronic_commerce", "business_registration"),
    "12.8": ("electronic_commerce", "information_technology", "indirect_tax", "telecom"),
    "12.9": ("consumer_protection", "electronic_commerce", "competition"),
}

#: The language(s) in which an economy's portal titles its laws.
TITLE_LANGS: dict[str, tuple[str, ...]] = {
    "SG": ("en",), "AU": ("en",), "MY": ("en",), "IN": ("en",), "CN": ("zh",), "MN": ("mn",),
    "TH": ("th",), "RU": ("ru",), "ID": ("id",), "LA": ("lo",), "TL": ("en", "pt"),
}


def groups(kind: str, lang: str) -> list[tuple[bool, list[str]]]:
    """[(is an instrument under an Act, [names of one law])] for a kind in one language."""
    out = []
    for part in (KINDS[kind].get(lang) or "").split("|"):
        part = part.strip()
        under = part.startswith("reg:")
        names = [n.strip() for n in part.removeprefix("reg:").split(" / ") if n.strip()]
        if names:
            out.append((under, names))
    return out


def kinds_of(indicator_ids) -> dict[str, list[str]]:
    """kind -> the indicators it was asked for, in the order the indicators name them; every
    indicator's first kind comes before any indicator's second."""
    ids = list(indicator_ids)
    out: dict[str, list[str]] = {}
    for n in range(max((len(INDICATOR_KINDS.get(i, ())) for i in ids), default=0)):
        for i in ids:
            row = INDICATOR_KINDS.get(i, ())
            if n < len(row):
                out.setdefault(row[n], [])
    for k in out:
        out[k] = [i for i in ids if k in INDICATOR_KINDS.get(i, ())]
    return out
