# Human check of the multi-chunk questions (issue #183, rewritten set)

About 10 minutes: 7 flagged questions and 8 control questions. The set of the first check was replaced (git history, commit 0a7d33b). Rules: [PREREG-183.md](PREREG-183.md) section 5.

For each question tick:

- **a** each quote answers its part of the question;
- **b** the question stands alone and nothing in it is ambiguous; the quote, read with the question, shows whom it is about;
- **c** the answer adds nothing from outside the book;
- **d** every listed passage is needed (no single one answers it all);
- **e** it asks for the passages to be combined (comparison, cause and effect, summary, or one passage naming the subject of the other), not for unrelated facts.

Write a failure beside the id. A question that fails is **dropped, not edited**: delete its line from `questions.multi.jsonl` and run `multichunk.py score` on the committed `rankings.multi.json` (no model run needed).

**One thing to decide.** 11 of the 40 questions are `bridge` questions (one passage names the subject, another gives what is asked). Your decision of 2026-11-29 named comparison, cause and effect, and summary. If bridge questions should not count, drop them all; the figures without them are in [RESULTS-183.md](RESULTS-183.md). Three of them (n68, n36, n27) are in the control sample.

## Flagged by the writer's own review

The reviewer is the model that wrote the questions (Claude, Sonnet 5.5), so this review is **not independent**.

### n2  (summary, 2 parts)

- **Question:** Vua Lý Thánh-tông được khen vừa có lòng nhân vừa có chí dũng: lòng nhân ấy thể hiện thế nào với người đang bị giam, còn chí dũng đem lại kết quả gì trước Chiêm-thành?
- **Answer:** Trời rét, vua cho tù chăn chiếu và mỗi ngày hai bữa ăn; đánh Chiêm-thành lần đầu không xong, vua quay lại đánh và bắt được vua Chiêm là Chế Củ.
- **Part 1**, chunk 122 (gold [122]): "Thánh-tông là một ông vua nhân-từ, có lòng thương dân; một năm trời làm rét lắm, Thánh-tông bảo những quan hầu gần rằng: « Trẫm ở trong cung ăn-mặc như thế này còn rét, nghĩ những tù-phạm giam trong ngục, phải trói buộc, cơm không có mà ăn, áo không có mà mặc; vả lại có người xét hỏi chưa xong, gian ngay chưa rõ, nhỡ rét quá mà chết thì thật là thương lắm ». Nói rồi truyền lấy chăn chiếu cho tù nằm, và mỗi ngày cho hai bữa ăn."
- **Part 2**, chunk 124 (gold [124]): "Vua Thánh-tông đã nhân mà lại dũng: nước Chiêm-thành hay sang quấy-nhiễu, ngài thân chinh đi đánh. Đánh lần đầu không thành công, đem quân trở về. Đi đến châu Cư-liên (?) nghe thấy người khen bà Nguyên-phi ở nhà giám quốc, trong nước được yên-trị, Thánh-tông nghĩ bụng rằng: « Người đàn-bà trị nước còn được như thế, mà mình đi đánh Chiêm-thành không thành công, thế ra đàn-ông hèn lắm à! » Lại đem quân trở lại đánh bắt được vua Chiêm-thành là Chế Củ"
- **Why flagged:** Two separate deeds joined by one phrase of praise; it may count as two look-ups.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n5  (compare, 2 parts)

- **Question:** Nhà Hán đối xử với nước Nam-việt của Triệu Đà khác nhau thế nào giữa lúc Cao-hậu cầm quyền và lúc Hán Văn-đế gửi thư làm hoà?
- **Answer:** Thời Cao-hậu nhà Hán cấm bán cho Nam-việt đồ vàng sắt, điền khí và gia súc cái; Hán Văn-đế thì cho bãi binh, thăm nom họ hàng ở Chân-định và sửa sang phần mộ của vua Triệu.
- **Part 1**, chunk 41 (gold [38, 41]): "Đến khi Cao-hậu làm triều, lại phân-biệt ra Trung-hoa, ngoại di, hạ lệnh cấm không được bán cho Nam-việt những đồ vàng sắt và điền-khí; còn ngựa, trâu, dê thì chỉ bán cho giống đực, chứ không bán cho giống cái."
- **Part 2**, chunk 39 (gold [39]): "Trẫm cũng nghe lời thư của nhà vua, thì đã bảo tướng-quân Bác-dương-hầu bãi binh về, còn anh em họ-hàng nhà vua ở Chân-định thì trẫm đã cho người thăm-nom, lại sai sửa-sang phần-mộ nhà vua, thật tử-tế."
- **Why flagged:** The second quote is inside a letter and says only 'trẫm' and 'nhà vua'; it does not name either ruler.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n22  (summary, 2 parts)

- **Question:** Bình-định-vương đối phó với viện binh nhà Minh ra sao: ông bố trí gì khi mới tiến quân ra Đông-đô, và năm sau, lúc viện binh sắp tới, ông chọn cách nào đối với thành Đông-quan?
- **Answer:** Năm 1426 ông sai các tướng chiếm giữ các nơi để chặn đường viện binh từ Vân-nam và Lưỡng Quảng; khi viện binh sắp đến, ông không đánh thành Đông-quan mà dưỡng quân đợi đánh viện binh.
- **Part 1**, chunk 288 (gold [288]): "QUÂN BÌNH-ĐỊNH-VƯƠNG TIẾN RA ĐÔNG-ĐÔ. Năm bính ngọ (1426) vương thấy tinh-binh của nhà Minh ở cả Nghệ-an, ở ngoài Đông-đô không có bao nhiêu người, bèn sai Lý Triện , Phạm văn Xảo , Trịnh Khả, Đỗ Bí ra đánh Quốc-oai, Quảng-oai, Gia-hưng, Quí-hóa, Đà-giang, Tam-đái (Bạch-hạc), Tuyên-quang để chặn đường viện binh ở Vân-nam sang."
- **Part 2**, chunk 300 (gold [300]): "Khi các tướng nghe viện binh của quân Minh sắp đến, nhiều người khuyên vương đánh ngay lấy thành Đông-quan để tuyệt đường nội ứng, nhưng vương không nghe, bảo rằng: « Việc đánh thành là hạ sách, nay ta hãy cứ dưỡng binh súc nhuệ để đợi quân địch đến thì ra đánh."
- **Why flagged:** The second quote calls Bình-định-vương only 'vương'.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n64  (summary, 2 parts)

- **Question:** Vai trò của thần Kim-qui với An-dương-vương từ đầu đến cuối: thần cho vua vật gì để chế nỏ, và khi vua chạy giặc đến bờ bể thì thần bảo kẻ giặc ở đâu?
- **Answer:** Thần cho một cái móng chân để làm lẫy nỏ; lúc cuối thần bảo giặc ngồi ngay sau lưng vua.
- **Part 1**, chunk 26 (gold [26, 27]): "Thần Kim-qui lại cho An-dương-vương một cái móng chân, để làm cái lẫy-nỏ."
- **Part 2**, chunk 28 (gold [28]): "An-dương-vương mới đem Mị Châu lên ngựa mà chạy về phía nam. Chạy đến núi Mộ-dạ (thuộc huyện Đông-thành, tỉnh Nghệ-an) gần bờ bể, vua thấy giặc đuổi kíp quá, mới khấn Kim-qui lên cứu, Kim-quy lên nói rằng: « Giặc ngồi sau lưng nhà vua đấy!"
- **Why flagged:** Two separate episodes about one figure; it may count as unrelated facts.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n66  (summary, 2 parts)

- **Question:** Tên gọi của đất Diễn-châu thay đổi qua hai lần ra sao: dưới đời Trần Duệ-tông được đổi thành gì, và khi Quý Ly cải tổ cách cai trị lại đổi tiếp thành gì?
- **Answer:** Đời Duệ-tông đổi Diễn-châu thành Diễn-châu-lộ; Quý Ly đổi Diễn-châu-lộ thành Vọng-giang-trấn.
- **Part 1**, chunk 225 (gold [225]): "vua Duệ Tông quyết ý đi đánh báo thù, bèn hạ chiếu luyện-tập quân-lính, làm chiến-thuyền, và tích lương-thảo để phòng việc chinh-chiến, rồi đặt thêm quân-hiệu, cho Quí Ly làm Tham-mưu-quân sự; đổi đất Hoan-châu làm Nghệ-an, Diễn-châu làm Diễn-châu-lộ"
- **Part 2**, chunk 239 (gold [239]): "Ở trong triều thì Quí Ly định lại phẩm-phục của các quan; nhất phẩm mặc áo sắc tía; nhị phẩm sắc đỏ; tam phẩm sắc hồng; tứ phẩm sắc lục; ngũ, lục, thất phẩm sắc biếc; bát, cửu phẩm sắc xanh; vô phẩm và hoằng-nô sắc trắng. Ở ngoài thì cải các lộ làm trấn, và đặt thêm quan chức ở lộ, phủ, v.v... Thanh-hóa đổi ra Thanh-đô-trấn; Quốc-oai là Quảng-oai-trấn; Đà-giang-lộ là Thiên-hưng-trấn; Nghệ-an-lộ là Lâm-an-trấn; Tràng-an-lộ là Thiên-quan-trấn; Diễn-châu-lộ là Vọng-giang-trấn"
- **Why flagged:** The second quote ('Diễn-châu-lộ là Vọng-giang-trấn') nearly gives away the first answer.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n89  (cause, 2 parts)

- **Question:** Trong thư cầu hoà, Hán Văn-đế trách Triệu Vũ-đế về điều gì làm hai bên không thông sứ được, và Triệu Vũ-đế đáp ứng bằng việc gì, kết quả ra sao?
- **Answer:** Văn-đế trách việc xưng đế hiệu thành hai đế quốc ganh nhau; Triệu Vũ-vương bỏ đế hiệu, từ đó Nam Bắc giao thông hoà hiếu.
- **Part 1**, chunk 40 (gold [40]): "Nhưng nhà vua cứ xưng đế hiệu, hai bên cùng là đế-quốc mà không sai sứ giao-thông, thế chẳng hóa ra ganh nhau ư? Ganh nhau mà không nhường, thì người nhân không thèm làm. « Trẫm nay xin cùng nhà vua gác bỏ điều cũ, từ rày trở đi, thông sứ như xưa. Vậy trẫm sai Lục Giả sang đem ý trẫm khuyên nhà vua nên nghe, chứ làm chi nhiều sự cướp bóc tai-hại ». Xem thư của Hán Văn-đế lời-lẽ tử-tế, thật là có nhân-từ, vì thế cho nên Triệu Vũ-đế phải chịu phục"
- **Part 2**, chunk 42 (gold [42]): "Từ khi Triệu Vũ-Vương chịu bỏ đế-hiệu, Nam, Bắc lại giao-thông hòa hiếu không có điều gì nữa."
- **Why flagged:** The second passage alone hints at what Văn-đế complained of.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n93  (compare, 2 parts)

- **Question:** Trong cơn loạn cuối nhà Lê, Quang Trị và Cung-hoàng được những ai đưa lên ngôi?
- **Answer:** Quang Trị do đảng Trịnh Duy Sản lập; Cung-hoàng do Mạc Đăng Dung cùng các quan trong triều lập.
- **Part 1**, chunk 344 (gold [344]): "Đảng Trịnh duy Sản bắt Phùng Mại chém ngay ở chỗ nghị-sự, rồi lập Quang Trị."
- **Part 2**, chunk 349 (gold [349]): "Mạc đăng Dung cùng với các quan ở trong triều lập Hoàng-đệ là Xuân lên làm vua, tức là Cung-hoàng"
- **Why flagged:** A comparison of two plain look-ups.
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

## Control sample (unflagged, `random.Random(1830)`)

### n87  (compare, 2 parts)

- **Question:** Vua Trần Thái-tông và vua Trần Nhân-tông đều từng lên ở núi Yên-tử. Hoàn cảnh và mục đích của hai lần ấy khác nhau ra sao?
- **Answer:** Thái-tông đang đêm trốn lên chùa Phù-vân vì bị Thủ Độ ép bỏ hoàng hậu, rồi bị đón về; Nhân-tông sau khi đi đánh Lào về thì tự bỏ đi tu.
- **Part 1**, chunk 148 (gold [148]): "Vua Thái-tông bị Thủ Độ hiếp chế như thế, trong bụng cũng không yên, đến đêm trốn ra, lên ở chùa Phù-vân, trên núi Yên-tử"
- **Part 2**, chunk 211 (gold [211]): "Đến khi Nhân-tông đi đánh Lào trở về, thì bỏ đi tu, trước ở chùa Võ-lâm (làng Võ-lâm, phủ Yên-khánh, tỉnh Ninh-bình), sau về ở An-tử-sơn"
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n68  (bridge, 2 parts)

- **Question:** Người mà Tô Hiến Thành tiến cử để thay mình giúp nước đang giữ chức gì, và theo quan chế định năm 1089 thì chức ấy thuộc ban văn hay ban võ, đứng dưới những bậc nào?
- **Answer:** Trần Trung Tá giữ chức Gián-nghị đại-phu; theo quan chế, đó là chức văn ban, dưới các bậc đại thần Thái-sư, Thái-phó, Thái-úy, Thiếu-sư, Thiếu-phó, Thiếu-úy.
- **Part 1**, chunk 139 (gold [139]): "Tô hiến Thành giúp vua Cao-tông trị nước, đến năm kỷ-hợi(1179) thì mất. Sử chép rằng khi ông đau có quan Tham-tri chính-sự là Vũ tán Đường , ngày đêm hầu-hạ. Đến khi bà Đỗ Thái-hậu ra thăm hỏi ngày sau ai thay được ông, ông tâu rằng: có quan Gián-nghị đại-phu Trần trung Tá"
- **Part 2**, chunk 127 (gold [127]): "Quan đại-thần thì có Thái-sư, Thái-phó, Thái-úy và Thiếu-sư, Thiếu-phó, Thiếu-úy. Ở dưới những bậc ấy, đàng văn-ban thì có Thượng-thư, tả hữu Tham-tri, tả hữu Gián-nghị đại-phu"
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n40  (compare, 2 parts)

- **Question:** Vua Lý Huệ-tông che chở người vợ họ Trần trước Thái-hậu thế nào, còn Trần Thủ Độ đối lại với ông ra sao sau khi ông đã đi tu?
- **Answer:** Huệ-tông sợ vợ bị đầu độc nên chia nửa phần ăn của mình và giữ bên cạnh cả ngày đêm; còn Thủ Độ vẫn định giết ông để trừ hậu hoạ.
- **Part 1**, chunk 142 (gold [142]): "Thái hậu định bỏ thuốc độc cho Trần-thị, nhưng Huệ-tông biết ý, đến bữa ăn thì ăn một nửa, còn một nửa cho Trần-thị ăn và ngày đêm không cho đi đâu."
- **Part 2**, chunk 146 (gold [146]): "Lý Huệ-tông tuy đã xuất gia đi ở chùa rồi nhưng Thủ Độ vẫn định bụng giết đi, cho khỏi sự lo về sau."
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n57  (cause, 2 parts)

- **Question:** Vua Lê Thánh-tông lập đạo Quảng-nam từ những vùng đất nào lấy được của Chiêm-thành, và việc có thêm đất ấy làm cách chia nước thay đổi ra sao?
- **Answer:** Lấy đất Đồ-bàn, Đại-chiêm và Cổ-lũy lập đạo Quảng-nam; từ đó 12 đạo được đặt lại thành 13 xứ.
- **Part 1**, chunk 336 (gold [336]): "Còn đất Đồ-bàn, đất Đại-chiêm và đất Cổ-lũy thì vua Thánh-tông lấy để lập thêm đạo Quảng-nam"
- **Part 2**, chunk 327 (gold [327]): "Sau nhân có đất Quảng-nam mới lấy của Chiêm-thành lại đặt ra làm 13 xứ"
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n36  (bridge, 2 parts)

- **Question:** Tòa thành mà vua Lý Thái-tổ dời đô đến rồi đổi tên là Thăng-long đã được ai đắp lại từ thời thuộc Đường, và quy mô bốn mặt của nó thế nào?
- **Answer:** Đó là thành Đại-la do Cao Biền đắp lại bên sông Tô-lịch, bốn mặt dài hơn 1982 trượng, cao hai trượng linh 6 thước.
- **Part 1**, chunk 114 (gold [114]): "Khi ra đến La-thành, Thái-tổ lấy cớ có điềm trông thấy rồng vàng hiện ra, bèn đổi Đại-la thành là Thăng-long thành"
- **Part 2**, chunk 79 (gold [79]): "Cao Biền đắp lại thành Đại-la ở bờ sông Tô-lịch . Thành ấy bốn mặt dài hơn 1982 trượng linh 5 thước, cao hai trượng linh 6 thước"
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n27  (bridge, 2 parts)

- **Question:** Tòa thành mà Lý Bôn chiếm giữ sau khi đuổi được Tiêu Tư về Tàu, trước đó đã được nhà Ngô chọn làm trị sở của châu nào, gồm những quận nào?
- **Answer:** Đó là thành Long-biên, trị sở của Giao-châu thời Ngô, gồm các quận Hợp-phố, Giao-chỉ, Cửu-chân và Nhật-nam.
- **Part 1**, chunk 64 (gold [64]): "có một người tên là Lý Bôn , tài kiêm văn võ, thấy nước mình trong thì quan-lại Tàu làm khổ, ngoài thì người Lâm-ấp cướp phá, bèn cùng với những người nghĩa-dũng nổi lên, đánh đuổi Tiêu Tư về Tàu, rồi chiếm giữ lấy thành Long-biên"
- **Part 2**, chunk 57 (gold [57]): "vua nhà Ngô lại lấy đất Nam-hải, Thương-ngô và Uất-lâm làm Quảng-châu , đặt châu-trị ở Phiên-ngung ; lấy đất Hợp-phố, Giao-chỉ, Cửu-chân, và Nhật-nam làm Giao-châu , đặt châu-trị ở Long-biên"
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n73  (compare, 2 parts)

- **Question:** Hai lần Phạm Văn Xảo được giao đối phó quân Minh kéo từ Vân-nam sang, cách đánh và kết quả mỗi lần khác nhau thế nào?
- **Answer:** Lần đầu ông đón đánh ở cầu Xa-lộc, quân địch thua phải lui giữ thành Tam-giang; lần sau ông giữ vững ở cửa Lê-hoa không ra đánh, đợi Liễu Thăng thua thì Mộc Thạnh sợ bỏ chạy và bị đuổi chém.
- **Part 1**, chunk 289 (gold [289]): "Phạm văn Xảo đến cầu Xa-lộc (?) thì gặp quân Vân-nam sang, đánh một trận, quân nghịch thua chạy về giữ thành Tam-giang."
- **Part 2**, chunk 303 (gold [303]): "Bấy giờ Mộc Thạnh với bọn Phạm văn Xảo và Trịnh Khả đang giữ nhau ở cửa Lê-hoa. Trước vương cũng đã liệu rằng Mộc Thạnh là người lão luyện tất chờ xem quân Liễu Thăng thắng bại thế nào rồi mới tiến, bèn sai đưa thư dặn bọn Văn Xảo cứ giữ vững chứ đừng ra đánh. Đến khi quân Liễu Thăng thua rồi, Vương cho những tên tì-tướng đã bắt được, đem những giấy má ấn tín lên cho Mộc Thạnh biết. Mộc Thạnh được tin ấy, sợ quá, đem quân chạy"
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

### n61  (cause, 2 parts)

- **Question:** Lý Hằng và Lý Quán của nhà Nguyên chết vì thứ gì khi quân Thoát Hoan tháo chạy, và về sau Hưng-đạo-vương cho rằng những cái chết ấy tác động thế nào đến quân Nguyên nếu chúng sang lần nữa?
- **Answer:** Cả hai trúng tên chết; Hưng-đạo-vương cho rằng quân Nguyên thấy tướng tử trận tất chột dạ, nghi sợ, không dám hết sức đánh.
- **Part 1**, chunk 188 (gold [188]): "Tướng nhà Nguyên là Lý Hằng bị tên bắn chết. Còn Thoát Hoan , Phàn Tiếp , A bát Xích , Lý Quán cố sức đánh lấy đường mà chạy. Sau thấy quân An-nam đuổi kíp quá, Thoát Hoan phải chui vào cái ống đồng để lên xe bắt quân kéo chạy. Về gần đến châu Tư-ninh lại gặp bọn Hưng-võ-vương Nghiễn và Hưng-hiếu-vương Úy đánh đuổi một trận nữa. Lý Quán trúng tên bắn chết."
- **Part 2**, chunk 191 (gold [191]): "Vả lại thấy Toa Đô, Lý Hằng, Lý Quán tử trận, tất cũng chột dạ, quân-tình đã sinh nghi-sợ, hẳn không dám hết sức mà đánh."
- [ ] a  [ ] b  [ ] c  [ ] d  [ ] e

## What the review changed before any ranking

- **Dropped:** `n91` (chunk 100 alone answers it). Replaced by `n100` from the next unread span.
- **Evidence extended** so the quote names its subject: n18, n22, n27, n56, n59, n64, n66, n68, n69, n89, n94.
- **Gold added** (other chunks that state a part, found by term search of the book, not by a retriever): n0, n5, n24, n32, n74.
- **Reworded** to remove an ambiguity, or a wording that let one passage answer alone: n6, n41, n53, n74, n83, n94.
- **Narrowed** (the question needs only two of the span's passages; the third adds nothing it asks): n22 (chunk 296 left out); n42 (chunk 243 left out); n56 (chunk 253 left out); n59 (chunk 24 left out); n69 (chunk 316 left out).
- **Relabelled** `bridge`: n6, n27, n36, n41, n52, n53, n56, n68, n79, n85, n94.

## Spans

Candidate spans 0 to 100 were read in order (40 used, 61 skipped); spans after 100 were not used, since the target was reached.

| Reason skipped | Spans |
|---|---|
| one passage alone answers it | 14, 20, 31, 48, 49, 63, 91 |
| different people or things that only share a name | 1, 13, 25, 62 |
| only a place or a title in common | 4, 8, 19, 51, 54, 60, 67, 98, 99 |
| two unrelated facts about one subject | 30, 35, 39, 50, 58, 78, 80, 84 |
| the passages do not relate to each other | 3, 7, 9, 10, 12, 16, 21, 26, 28, 29, 33, 34, 44, 45, 46, 47, 55, 65, 70, 71, 72, 75, 76, 77, 81, 82, 86, 88, 90, 92, 95, 96, 97 |
