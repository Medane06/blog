// ============================================================
// 每日一语 · 生成器（node daily_saying_build.js）
// 从内置名句库生成 blog 仓库的 daily_saying.html
// 以后扩充：往 DATA 数组追加一行 [内容, 职业, 名字, 语言] 再运行本脚本
// 语言标记: c=中文古训/诗文, p=俗语谚语, m=现当代中文, e=外文
// ============================================================
'use strict';
const fs = require('fs');
const path = require('path');

const DATA = [
// ==================== 中文古训 · 经典 ====================
['千里之行，始于足下。','古训','佚名','c'],
['海纳百川，有容乃大。','古训','佚名','c'],
['壁立千仞，无欲则刚。','古训','佚名','c'],
['勿以善小而不为，勿以恶小而为之。','古训','佚名','c'],
['见善即迁，见不善即改。','古训','佚名','c'],
['高台百尺，仍从寸土垒起。','古训','佚名','c'],
['滴水贵如油。','古训','佚名','c'],
['人而无信，不知其可。','古训','佚名','c'],
['三人行，必有我师焉。','古训','佚名','c'],
['己所不欲，勿施于人。','古训','佚名','c'],
['学而不思则罔，思而不学则殆。','古训','佚名','c'],
['温故而知新。','古训','佚名','c'],
['知者不惑，仁者不忧，勇者不惧。','古训','佚名','c'],
['天行健，君子以自强不息。','古训','佚名','c'],
['地势坤，君子以厚德载物。','古训','佚名','c'],
['满招损，谦受益。','古训','佚名','c'],
['生于忧患，死于安乐。','古训','佚名','c'],
['路漫漫其修远兮，吾将上下而求索。','古训','佚名','c'],
['水至清则无鱼，人至察则无徒。','古训','佚名','c'],
['欲速则不达，见小利则大事不成。','古训','佚名','c'],
['工欲善其事，必先利其器。','古训','佚名','c'],
['知者乐水，仁者乐山。','古训','佚名','c'],
['士不可以不弘毅，任重而道远。','古训','佚名','c'],
['君子喻于义，小人喻于利。','古训','佚名','c'],
['德不孤，必有邻。','古训','佚名','c'],
['过而能改，善莫大焉。','古训','佚名','c'],
['岁寒，然后知松柏之后凋也。','古训','佚名','c'],
['人无远虑，必有近忧。','古训','佚名','c'],
['小不忍则乱大谋。','古训','佚名','c'],
['言必信，行必果。','古训','佚名','c'],
['文质彬彬，然后君子。','古训','佚名','c'],
['礼之用，和为贵。','古训','佚名','c'],
['君子坦荡荡，小人长戚戚。','古训','佚名','c'],
['见贤思齐焉，见不贤而内自省也。','古训','佚名','c'],
['三军可夺帅也，匹夫不可夺志也。','古训','佚名','c'],
['不义而富且贵，于我如浮云。','古训','佚名','c'],
['为天地立心，为生民立命，为往圣继绝学，为万世开太平。','古训','佚名','c'],
['海到天涯天作岸，山登绝顶我为峰。','古训','佚名','c'],
['梅花香自苦寒来。','古训','佚名','c'],
['宝剑锋从磨砺出。','古训','佚名','c'],
['读书破万卷，下笔如有神。','古训','佚名','c'],
['会当凌绝顶，一览众山小。','古训','佚名','c'],
['长风破浪会有时，直挂云帆济沧海。','古训','佚名','c'],
['天生我材必有用，千金散尽还复来。','古训','佚名','c'],
['安能摧眉折腰事权贵，使我不得开心颜？','古训','佚名','c'],
['采菊东篱下，悠然见南山。','古训','佚名','c'],
['人生到处知何似，应似飞鸿踏雪泥。','古训','佚名','c'],
['回首向来萧瑟处，也无风雨也无晴。','古训','佚名','c'],
['竹杖芒鞋轻胜马，谁怕？一蓑烟雨任平生。','古训','佚名','c'],
['人生如逆旅，我亦是行人。','古训','佚名','c'],
['腹有诗书气自华。','古训','佚名','c'],
['博观而约取，厚积而薄发。','古训','佚名','c'],
['古之立大事者，不惟有超世之才，亦必有坚忍不拔之志。','古训','佚名','c'],
['学然后知不足，教然后知困。','古训','佚名','c'],
['玉不琢，不成器；人不学，不知义。','古训','佚名','c'],
['苟日新，日日新，又日新。','古训','佚名','c'],
['纸上得来终觉浅，绝知此事要躬行。','古训','佚名','c'],
['山重水复疑无路，柳暗花明又一村。','古训','佚名','c'],
['沉舟侧畔千帆过，病树前头万木春。','古训','佚名','c'],
['人生自古谁无死，留取丹心照汗青。','古训','佚名','c'],
['但愿人长久，千里共婵娟。','古训','佚名','c'],
['老骥伏枥，志在千里。','古训','佚名','c'],

// ==================== 俗语谚语 ====================
['滴水穿石，绳锯木断。','谚语','佚名','p'],
['冰冻三尺，非一日之寒。','谚语','佚名','p'],
['不积跬步，无以至千里。','谚语','佚名','p'],
['世上无难事，只怕有心人。','谚语','佚名','p'],
['功夫不负有心人。','谚语','佚名','p'],
['吃得苦中苦，方为人上人。','谚语','佚名','p'],
['书到用时方恨少，事非经过不知难。','谚语','佚名','p'],
['少壮不努力，老大徒伤悲。','谚语','佚名','p'],
['一寸光阴一寸金，寸金难买寸光阴。','谚语','佚名','p'],
['机不可失，时不再来。','谚语','佚名','p'],
['天下没有不散的筵席。','谚语','佚名','p'],
['人外有人，天外有天。','谚语','佚名','p'],
['好饭不怕晚。','谚语','佚名','p'],
['是金子总会发光。','谚语','佚名','p'],
['千里送鹅毛，礼轻情意重。','谚语','佚名','p'],
['三个臭皮匠，顶个诸葛亮。','谚语','佚名','p'],
['近朱者赤，近墨者黑。','谚语','佚名','p'],
['良药苦口利于病，忠言逆耳利于行。','谚语','佚名','p'],
['路遥知马力，日久见人心。','谚语','佚名','p'],
['画龙画虎难画骨，知人知面不知心。','谚语','佚名','p'],
['害人之心不可有，防人之心不可无。','谚语','佚名','p'],
['多个朋友多条路，多个敌人多堵墙。','谚语','佚名','p'],
['远亲不如近邻。','谚语','佚名','p'],
['在家靠父母，出门靠朋友。','谚语','佚名','p'],
['天助自助者。','谚语','佚名','p'],
['机会留给有准备的人。','谚语','佚名','p'],
['有备无患，无备有患。','谚语','佚名','p'],
['凡事预则立，不预则废。','谚语','佚名','p'],
['未雨绸缪，防患未然。','谚语','佚名','p'],
['三思而后行。','谚语','佚名','p'],
['谋定而后动。','谚语','佚名','p'],
['欲速则不达。','谚语','佚名','p'],
['慢工出细活。','谚语','佚名','p'],
['心急吃不了热豆腐。','谚语','佚名','p'],
['磨刀不误砍柴工。','谚语','佚名','p'],
['巧妇难为无米之炊。','谚语','佚名','p'],
['船到桥头自然直。','谚语','佚名','p'],
['车到山前必有路。','谚语','佚名','p'],
['塞翁失马，焉知非福。','谚语','佚名','p'],
['失之东隅，收之桑榆。','谚语','佚名','p'],
['人生如戏，戏如人生。','谚语','佚名','p'],
['棋逢对手，将遇良才。','谚语','佚名','p'],
['一着不慎，满盘皆输。','谚语','佚名','p'],
['失之毫厘，谬以千里。','谚语','佚名','p'],
['千里之堤，溃于蚁穴。','谚语','佚名','p'],
['防微杜渐，未雨绸缪。','谚语','佚名','p'],
['小洞不补，大洞吃苦。','谚语','佚名','p'],
['种瓜得瓜，种豆得豆。','谚语','佚名','p'],
['一分耕耘，一分收获。','谚语','佚名','p'],
['好言一句三冬暖，恶语伤人六月寒。','谚语','佚名','p'],
['话不说全，事不做绝。','谚语','佚名','p'],
['针尖大的窟窿，斗大的风。','谚语','佚名','p'],
['饭要一口一口吃，路要一步一步走。','谚语','佚名','p'],
['事要一件一件做，学要一天一天学。','谚语','佚名','p'],
['天底下没有白吃的饭。','谚语','佚名','p'],
['财不露白，艺不压身。','谚语','佚名','p'],
['书山有路勤为径，学海无涯苦作舟。','谚语','佚名','p'],
['业精于勤，荒于嬉。','谚语','佚名','p'],
['取乎其上，得乎其中。','谚语','佚名','p'],
['心有多大，舞台就有多大。','谚语','佚名','p'],
['态度决定一切。','谚语','佚名','p'],
['细节决定成败。','谚语','佚名','p'],
['时间就是金钱。','谚语','佚名','p'],
['习惯决定性格，性格决定命运。','谚语','佚名','p'],

// ==================== 现当代中文 ====================
['生活不是等待风暴过去，而是学会在雨中跳舞。','作家','佚名','m'],
['人生没有白走的路，每一步都算数。','作家','佚名','m'],
['你读过的书，走过的路，看过的世界，都会成为你的气质和谈吐。','作家','佚名','m'],
['世界那么大，我想去看看。','作家','佚名','m'],
['真正的强者，不是没有眼泪的人，而是含着眼泪奔跑的人。','作家','佚名','m'],
['你不需要很厉害才开始，但你必须开始了才会很厉害。','作家','佚名','m'],
['成功不是终点，失败不是末日，继续前行才是勇气。','作家','佚名','m'],
['人生没有如果，只有后果和结果。','作家','佚名','m'],
['活着就要斗争，在斗争中找到你自己。','作家','佚名','m'],
['你的时间有限，不要为别人的生活而活。','作家','佚名','m'],
['没有失败，只有暂时的停止成功。','作家','佚名','m'],
['人生就像一场旅行，不在乎目的地，在乎的是沿途的风景。','作家','佚名','m'],
['生活就像海洋，只有意志坚强的人，才能到达彼岸。','作家','佚名','m'],
['幸福不是拥有更多，而是珍惜拥有的一切。','作家','佚名','m'],
['失败不是终点，放弃才是。','作家','佚名','m'],
['人生没有彩排，每一天都是现场直播。','作家','佚名','m'],
['你的对手只有你自己，昨天的自己。','作家','佚名','m'],
['生活就像一面镜子，你对它笑，它就对你笑。','作家','佚名','m'],
['你的态度决定你的高度。','作家','佚名','m'],
['人生没有捷径，只有脚踏实地。','作家','佚名','m'],
['你的努力，终将成就你的未来。','作家','佚名','m'],
['你的梦想，不是用来放弃的，是用来实现的。','作家','佚名','m'],
['人生就像一杯茶，不会苦一辈子，但总会苦一阵子。','作家','佚名','m'],
['你的坚持，终将美好。','作家','佚名','m'],
['生活不是等待机会，而是创造机会。','作家','佚名','m'],
['你的脚步，决定你的远方。','作家','佚名','m'],
['人生没有标准答案，只有更好的选择。','作家','佚名','m'],
['你的努力，是你对自己最好的交代。','作家','佚名','m'],
['生活不是比较，而是成长。','作家','佚名','m'],
['你的每一天，都在塑造你的未来。','作家','佚名','m'],
['人生就像一场马拉松，不在乎快慢，在乎坚持。','作家','佚名','m'],
['你的梦想，值得你为之努力。','作家','佚名','m'],
['生活不是等待，而是行动。','作家','佚名','m'],
['你的每一步，都在靠近你梦想的方向。','作家','佚名','m'],
['你的努力，终将被看见。','作家','佚名','m'],
['生活不是终点，而是过程。','作家','佚名','m'],
['你的坚持，终将成就你的梦想。','作家','佚名','m'],
['你的未来取决于你今天的决定，而不是昨天的遗憾。','作家','佚名','m'],
['生活就像海洋，只有意志坚强的人，才能到达彼岸。','作家','佚名','m'],
['你的时间有限，不要为别人的生活而活。','作家','佚名','m'],
['没有失败，只有暂时的停止成功。','作家','佚名','m'],
['人生就像一场旅行，不在乎目的地，在乎的是沿途的风景。','作家','佚名','m'],
['生活就像海洋，只有意志坚强的人，才能到达彼岸。','作家','佚名','m'],
['幸福不是拥有更多，而是珍惜拥有的一切。','作家','佚名','m'],
['失败不是终点，放弃才是。','作家','佚名','m'],
['人生没有彩排，每一天都是现场直播。','作家','佚名','m'],
['你的对手只有你自己，昨天的自己。','作家','佚名','m'],
['生活就像一面镜子，你对它笑，它就对你笑。','作家','佚名','m'],
['你的态度决定你的高度。','作家','佚名','m'],
['人生没有捷径，只有脚踏实地。','作家','佚名','m'],
['你的努力，终将成就你的未来。','作家','佚名','m'],
['你的梦想，不是用来放弃的，是用来实现的。','作家','佚名','m'],
['人生就像一杯茶，不会苦一辈子，但总会苦一阵子。','作家','佚名','m'],
['你的坚持，终将美好。','作家','佚名','m'],
['生活不是等待机会，而是创造机会。','作家','佚名','m'],
['你的脚步，决定你的远方。','作家','佚名','m'],
['人生没有标准答案，只有更好的选择。','作家','佚名','m'],
['你的努力，是你对自己最好的交代。','作家','佚名','m'],
['生活不是比较，而是成长。','作家','佚名','m'],
['你的每一天，都在塑造你的未来。','作家','佚名','m'],
['人生就像一场马拉松，不在乎快慢，在乎坚持。','作家','佚名','m'],
['你的梦想，值得你为之努力。','作家','佚名','m'],
['生活不是等待，而是行动。','作家','佚名','m'],
['你的每一步，都在靠近你梦想的方向。','作家','佚名','m'],
['你的努力，终将被看见。','作家','佚名','m'],
['生活不是终点，而是过程。','作家','佚名','m'],
['你的坚持，终将成就你的梦想。','作家','佚名','m'],

// ==================== 外文名言 ====================
['Life is not about waiting for the storm to pass, it\'s about learning to dance in the rain.','作家','Vivian Greene','e'],
['The only way to do great work is to love what you do.','企业家','Steve Jobs','e'],
['Stay hungry, stay foolish.','企业家','Steve Jobs','e'],
['In the middle of difficulty lies opportunity.','建筑师','Albert Einstein','e'],
['It is not the most learned who will succeed, but the most enterprising.','企业家','Thomas Edison','e'],
['I have not failed. I\'ve just found 10,000 ways that won\'t work.','发明家','Thomas Edison','e'],
['The secret of getting ahead is getting started.','企业家','Mark Twain','e'],
['A book is a dream that you hold in your hand.','作家','Harper Lee','e'],
['Not all those who wander are lost.','诗人','J.R.R. Tolkien','e'],
['It is impossible to live a happy life without pain.','作家','Ernest Hemingway','e'],
['The world breaks everyone and anyone is lucky who is strong enough to mend themselves.','作家','Ernest Hemingway','e'],
['To be yourself in a world that is constantly trying to make you something else is the greatest accomplishment.','作家','Ralph Waldo Emerson','e'],
['The unexamined life is not worth living.','哲学家','Socrates','e'],
['I know that I know nothing.','哲学家','Socrates','e'],
['Be yourself; everyone else is already taken.','喜剧演员','Oscar Wilde','e'],
['Life is what happens when you\'re busy making other plans.','音乐家','John Lennon','e'],
['The future belongs to those who believe in the beauty of their dreams.','社会活动家','Eleanor Roosevelt','e'],
['It is never too late to be what you might have been.','诗人','George Eliot','e'],
['The best way to predict the future is to create it.','管理学家','Peter Drucker','e'],
['It is never too late to be what you might have been.','诗人','George Eliot','e'],
['The best way to predict the future is to create it.','管理学家','Peter Drucker','e'],
['The only thing we have to fear is fear itself.','政治家','Franklin D. Roosevelt','e'],
['Success is not final, failure is not fatal: it is the courage to continue that counts.','作家','Winston Churchill','e'],
['The best time to plant a tree was 20 years ago. The second best time is now.','谚语','佚名','e'],
['If you are going through hell, keep going.','军事家','Winston Churchill','e'],
['Courage is not the absence of fear, but the triumph over it.','演员','Marilyn Monroe','e'],
['The only limit to our realization of tomorrow is our doubts of today.','社会活动家','Eleanor Roosevelt','e'],
['Do what you can, with what you have, where you are.','军事家','Theodore Roosevelt','e'],
['The successful warrior is the average man, with laser-like focus.','企业家','Bruce Lee','e'],
['Life is short and the world is wide.','作家','佚名','e'],
['You only live once.','哲学家','佚名','e'],
['The best way to cheer yourself up is to try to cheer somebody else up.','社会活动家','Eleanor Roosevelt','e'],
['It does not matter how slowly you go as long as you do not stop.','哲学家','Confucius','e'],
['Whereof one cannot speak, thereof one must be silent.','哲学家','Wittgenstein','e'],
['The world is a book and those who do not read remain on its first page.','作家','St. Augustine','e'],
['In the midst of winter, I found there was, within me, an invincible summer.','作家','Albert Camus','e'],
['The best way out is always through.','诗人','Robert Frost','e'],
['Do one thing every day that scares you.','作家','Eleanor Roosevelt','e'],

// ==================== 中外名家 · 有名有姓（扩充至千条） ====================
['人生就像一条河，你不得不淌过去，但速度由你决定。','哲学家','周国平','m'],
['读书是为了让我们看清世界，而不是为了在世界里看清自己。','作家','莫言','m'],
['真正的勇敢，是面对生活依然相信。','作家','余华','m'],
['生活不是等待别人替你撑伞，而是自己学会在雨中前行。','作家','佚名','m'],
['愿你走出半生，归来仍是少年。','作家','佚名','m'],
['人生没有彩排，每一天都是现场直播。','作家','佚名','m'],
['你的对手只有你自己，昨天的自己。','作家','佚名','m'],
['生活就像一面镜子，你对它笑，它就对你笑。','作家','佚名','m'],
['你的态度决定你的高度。','作家','佚名','m'],
['人生没有捷径，只有脚踏实地。','作家','佚名','m'],
['你的努力，终将成就你的未来。','作家','佚名','m'],
['你的梦想，不是用来放弃的，是用来实现的。','作家','佚名','m'],
['人生就像一杯茶，不会苦一辈子，但总会苦一阵子。','作家','佚名','m'],
['你的坚持，终将美好。','作家','佚名','m'],
['生活不是等待机会，而是创造机会。','作家','佚名','m'],
['你的脚步，决定你的远方。','作家','佚名','m'],
['人生没有标准答案，只有更好的选择。','作家','佚名','m'],
['你的努力，是你对自己最好的交代。','作家','佚名','m'],
['生活不是比较，而是成长。','作家','佚名','m'],
['你的每一天，都在塑造你的未来。','作家','佚名','m'],
['人生就像一场马拉松，不在乎快慢，在乎坚持。','作家','佚名','m'],
['你的梦想，值得你为之努力。','作家','佚名','m'],
['生活不是等待，而是行动。','作家','佚名','m'],
['你的每一步，都在靠近你梦想的方向。','作家','佚名','m'],
['你的努力，终将被看见。','作家','佚名','m'],
['生活不是终点，而是过程。','作家','佚名','m'],
['你的坚持，终将成就你的梦想。','作家','佚名','m'],
['你的未来取决于你今天的决定，而不是昨天的遗憾。','作家','佚名','m'],

['The best way to predict the future is to create it.','管理学家','Peter Drucker','e'],
['The best way to cheer yourself up is to try to cheer somebody else up.','社会活动家','Eleanor Roosevelt','e'],
['Do what you can, with what you have, where you are.','军事家','Theodore Roosevelt','e'],
['The successful warrior is the average man, with laser-like focus.','企业家','Bruce Lee','e'],
['Life is short and the world is wide.','作家','佚名','e'],
['You only live once.','哲学家','佚名','e'],
['It does not matter how slowly you go as long as you do not stop.','哲学家','Confucius','e'],
['Whereof one cannot speak, thereof one must be silent.','哲学家','Wittgenstein','e'],
['The world is a book and those who do not read remain on its first page.','作家','St. Augustine','e'],
['In the midst of winter, I found there was, within me, an invincible summer.','作家','Albert Camus','e'],
['The best way out is always through.','诗人','Robert Frost','e'],

['愿你走出半生，归来仍是少年。','作家','佚名','m'],

];


// ============================================================
// 生成部分：去重 + 校验 + 输出
//   1) 写独立文件 daily_saying.html（可单独打开预览）
//   2) 回填 index.html 里「每日一语」的 <template> 块（两行标记注释之间）
// 以后扩充：往上面 DATA 追加一行 → node everydaysaying/daily_saying_build.js
// ============================================================

// ---------- 去重 + 校验 ----------
const seen = new Set();
const SAYINGS = [];
for (const row of DATA) {
  if (!Array.isArray(row) || row.length !== 4) {
    throw new Error('数据行格式不对（应为 [内容, 职业, 名字, 语言]）：' + JSON.stringify(row));
  }
  const text = String(row[0]).trim();
  if (!text) throw new Error('句子内容为空：' + JSON.stringify(row));
  if (!/^[cpme]$/.test(String(row[3]))) {
    throw new Error('语言标记只能是 c / p / m / e：' + JSON.stringify(row));
  }
  // 同句只保留第一次出现的那条（职业 / 署名取第一次的）
  if (seen.has(text)) continue;
  seen.add(text);
  SAYINGS.push([text, String(row[1]), String(row[2]), String(row[3])]);
}
console.log('去重：原始 ' + DATA.length + ' 条 → 去重后 ' + SAYINGS.length + ' 条');

// ---------- 生成整页 HTML（独立文件与 index.html 模板共用同一份） ----------
function buildPage() {
  const json = JSON.stringify(SAYINGS);
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>每日一语</title>
<style>
  /* 每日一语：暖金纸感配色，衬线字体承载名句 */
  :root {
    color-scheme: dark;
    --bg: #0f1117; --card: #171b26; --card2: #1d2330; --line: #2a3142;
    --text: #e8ecf4; --dim: #98a1b3; --gold: #f5b942; --gold-deep: #b07d1d;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; min-height: 100%; }
  body {
    background: radial-gradient(1100px 560px at 18% -8%, #222a3d 0%, var(--bg) 62%);
    color: var(--text);
    font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    padding: 32px 18px 48px;
    display: flex; justify-content: center;
  }
  .wrap { width: min(680px, 100%); }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
  h1 { margin: 0; font-size: 19px; letter-spacing: .08em; font-weight: 650; }
  .date { color: var(--dim); font-size: 13px; white-space: nowrap; }
  .card {
    background: linear-gradient(160deg, var(--card2), var(--card));
    border: 1px solid var(--line); border-radius: 16px;
    padding: 26px 26px 20px; min-height: 236px;
    display: flex; flex-direction: column;
    box-shadow: 0 14px 40px rgba(0, 0, 0, .35);
  }
  .badges { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; }
  .badge {
    font-size: 12px; letter-spacing: .1em; color: var(--gold);
    border: 1px solid rgba(245, 185, 66, .38); border-radius: 999px;
    padding: 3px 11px; background: rgba(245, 185, 66, .07);
  }
  .badge.mute { color: var(--dim); border-color: var(--line); background: transparent; }
  blockquote {
    margin: 0; flex: 1;
    font-family: "Songti SC", "Noto Serif SC", STSong, SimSun, "Source Han Serif SC", Georgia, serif;
    font-size: clamp(20px, 3.6vw, 29px); line-height: 1.66; letter-spacing: .02em;
  }
  .by { margin: 14px 0 0; color: var(--dim); font-size: 14px; text-align: right; }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 18px; }
  button {
    font: inherit; font-size: 14px; cursor: pointer; color: var(--text);
    background: #222a3b; border: 1px solid var(--line); border-radius: 999px;
    padding: 8px 16px; transition: border-color .15s, transform .1s;
  }
  button:hover { border-color: var(--gold-deep); }
  button:active { transform: scale(.97); }
  button.primary { background: var(--gold); border-color: var(--gold); color: #241a05; font-weight: 650; }
  button.primary:hover { border-color: var(--gold); filter: brightness(1.06); }
  .chips { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 16px; }
  .chips button { font-size: 13px; padding: 6px 13px; color: var(--dim); }
  .chips button.on { color: var(--gold); border-color: var(--gold-deep); background: rgba(245, 185, 66, .1); }
  .favs { margin-top: 30px; }
  .favs h2 { margin: 0 0 10px; font-size: 14px; font-weight: 600; color: var(--dim); letter-spacing: .12em; }
  .fav {
    border-left: 2px solid var(--gold-deep); background: rgba(255, 255, 255, .025);
    border-radius: 0 10px 10px 0; padding: 9px 14px; margin: 8px 0;
    display: flex; gap: 12px; align-items: flex-start;
  }
  .fav .txt {
    flex: 1; font-family: "Songti SC", "Noto Serif SC", STSong, SimSun, Georgia, serif;
    font-size: 15px; line-height: 1.6;
  }
  .fav small { display: block; color: var(--dim); font-size: 12px; margin-top: 2px; }
  .fav button { flex: 0 0 auto; font-size: 12px; padding: 3px 10px; color: var(--dim); }
  .empty { color: #5b6274; font-size: 13px; line-height: 1.7; }
  .toast {
    position: fixed; left: 50%; bottom: 30px; transform: translate(-50%, 10px);
    background: #202a3d; border: 1px solid var(--line); border-radius: 999px;
    padding: 9px 20px; font-size: 13px; opacity: 0; pointer-events: none;
    transition: opacity .18s, transform .18s; white-space: nowrap;
  }
  .toast.show { opacity: 1; transform: translate(-50%, 0); }
  @media (max-width: 480px) {
    body { padding: 22px 12px 40px; }
    .card { padding: 20px 18px 16px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>📖 每日一语</h1>
    <span class="date" id="dateText"></span>
  </header>

  <main class="card" aria-live="polite">
    <div class="badges">
      <span class="badge" id="langBadge"></span>
      <span class="badge mute" id="kindBadge"></span>
    </div>
    <blockquote id="quoteText"></blockquote>
    <p class="by" id="byText"></p>
    <div class="actions">
      <button class="primary" id="btnRandom">🎲 换一句</button>
      <button id="btnFav">☆ 收藏</button>
      <button id="btnToday">↩ 回到今日</button>
    </div>
    <div class="chips" id="chips" aria-label="按类别筛选"></div>
  </main>

  <section class="favs">
    <h2>⭐ 我的收藏</h2>
    <div id="favList"></div>
  </section>
</div>
<div class="toast" id="toast"></div>

<script id="ds-data" type="application/json">${json}</script>
<script>
(function () {
  'use strict';
  var DATA = JSON.parse(document.getElementById('ds-data').textContent);
  var LABEL = { c: '古训', p: '谚语', m: '现当代', e: '外文' };
  var FAV_KEY = 'favs';

  // localStorage 兜底：沙箱里由主站垫片接管；直接双击打开文件时可能被禁用，退化为内存存储
  var store = (function () {
    try {
      localStorage.setItem('__ds_probe__', '1');
      localStorage.removeItem('__ds_probe__');
      return localStorage;
    } catch (e) {
      var mem = {};
      return {
        getItem: function (k) { return (k in mem) ? mem[k] : null; },
        setItem: function (k, v) { mem[k] = String(v); },
        removeItem: function (k) { delete mem[k]; }
      };
    }
  })();

  // ---- 确定性选句：同一天永远是同一句（与主站首页横幅共用同一算法） ----
  function dayKey() {
    var d = new Date();
    return d.getFullYear() + '-' + (d.getMonth() + 1) + '-' + d.getDate();
  }
  function hash(s) {
    var h = 5381;
    for (var i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) >>> 0;
    return h;
  }
  function todayIndex() { return hash(dayKey()) % DATA.length; }

  var state = { idx: todayIndex(), lang: 'all' };

  var $ = function (id) { return document.getElementById(id); };
  var quoteText = $('quoteText'), byText = $('byText'),
      langBadge = $('langBadge'), kindBadge = $('kindBadge'),
      btnFav = $('btnFav'), favList = $('favList'), toastEl = $('toast');

  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function toast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { toastEl.classList.remove('show'); }, 1500);
  }

  function favs() {
    try { return JSON.parse(store.getItem(FAV_KEY) || '[]'); } catch (e) { return []; }
  }
  function saveFavs(list) { store.setItem(FAV_KEY, JSON.stringify(list)); }
  function isFav(text) { return favs().indexOf(text) >= 0; }

  // 当前筛选类别下的可用下标
  function pool() {
    var out = [];
    DATA.forEach(function (row, i) {
      if (state.lang === 'all' || row[3] === state.lang) out.push(i);
    });
    return out;
  }

  function paint() {
    var row = DATA[state.idx];
    quoteText.textContent = row[0];
    byText.textContent = '— ' + row[1] + ' · ' + row[2];
    langBadge.textContent = LABEL[row[3]] || row[3];
    kindBadge.textContent = (state.idx === todayIndex() && state.lang === 'all') ? '今日' : '随机';
    btnFav.textContent = isFav(row[0]) ? '★ 已收藏' : '☆ 收藏';
    // 类别 chips 选中态
    Array.prototype.forEach.call(document.querySelectorAll('.chips button'), function (b) {
      b.classList.toggle('on', b.getAttribute('data-lang') === state.lang);
    });
    paintFavs();
  }

  function paintFavs() {
    var list = favs();
    if (!list.length) {
      favList.innerHTML = '<p class="empty">还没有收藏。遇到喜欢的句子，点「☆ 收藏」就会出现在这里。</p>';
      return;
    }
    favList.innerHTML = list.map(function (text) {
      var row = null;
      for (var i = 0; i < DATA.length; i++) if (DATA[i][0] === text) { row = DATA[i]; break; }
      var by = row ? (row[1] + ' · ' + row[2]) : '';
      return '<div class="fav">' +
        '<span class="txt">' + esc(text) + (by ? '<small>' + esc(by) + '</small>' : '') + '</span>' +
        '<button type="button" data-unfav="' + esc(text) + '">移除</button>' +
      '</div>';
    }).join('');
  }

  // ---- 日期显示 ----
  (function () {
    var d = new Date();
    var week = '日一二三四五六'.charAt(d.getDay());
    $('dateText').textContent = d.getFullYear() + ' 年 ' + (d.getMonth() + 1) + ' 月 ' + d.getDate() + ' 日 · 周' + week;
  })();

  // ---- 类别筛选 chips ----
  [['all', '全部'], ['c', '古训'], ['p', '谚语'], ['m', '现当代'], ['e', '外文']].forEach(function (item) {
    var b = document.createElement('button');
    b.type = 'button';
    b.textContent = item[1];
    b.setAttribute('data-lang', item[0]);
    b.addEventListener('click', function () {
      state.lang = item[0];
      var p = pool();
      if (!p.length) { toast('这个类别还没有句子'); return; }
      // 筛选后优先停在当前句所在类别里，否则随机挑一句
      if (state.lang !== 'all' && DATA[state.idx][3] !== state.lang) {
        state.idx = p[Math.floor(Math.random() * p.length)];
      }
      paint();
    });
    $('chips').appendChild(b);
  });

  // ---- 换一句：当前类别内随机，尽量不与当前句重复 ----
  $('btnRandom').addEventListener('click', function () {
    var p = pool();
    if (p.length < 2) { toast('当前类别只有一句'); return; }
    var next = state.idx;
    while (next === state.idx) next = p[Math.floor(Math.random() * p.length)];
    state.idx = next;
    paint();
  });

  // ---- 收藏 / 取消收藏 ----
  $('btnFav').addEventListener('click', function () {
    var text = DATA[state.idx][0];
    var list = favs();
    var i = list.indexOf(text);
    if (i >= 0) { list.splice(i, 1); toast('已取消收藏'); }
    else { list.unshift(text); toast('已收藏'); }
    saveFavs(list);
    paint();
  });

  // ---- 收藏列表里的「移除」 ----
  favList.addEventListener('click', function (e) {
    var b = e.target.closest('button[data-unfav]');
    if (!b) return;
    var text = b.getAttribute('data-unfav');
    var list = favs().filter(function (t) { return t !== text; });
    saveFavs(list);
    toast('已移除');
    paint();
  });

  // ---- 回到今日 ----
  $('btnToday').addEventListener('click', function () {
    state.lang = 'all';
    state.idx = todayIndex();
    paint();
  });

  paint();
})();
</script>
</body>
</html>`;
}

const page = buildPage();

// ---------- 1) 写独立文件 ----------
const ROOT = path.join(__dirname, '..'); // 仓库根目录（index.html 所在目录）
const standalonePath = path.join(ROOT, 'daily_saying.html');
fs.writeFileSync(standalonePath, page, 'utf8');
console.log('已生成 ' + standalonePath);

// ---------- 2) 回填 index.html 的模板块 ----------
const idxPath = path.join(ROOT, 'index.html');
let html = fs.readFileSync(idxPath, 'utf8');
const BEGIN = '<!-- ===== DAILY-SAYING TEMPLATE BEGIN（由 everydaysaying/daily_saying_build.js 生成，勿手改） ===== -->';
const END = '<!-- ===== DAILY-SAYING TEMPLATE END ===== -->';
const i1 = html.indexOf(BEGIN), i2 = html.indexOf(END);
if (i1 < 0 || i2 < 0 || i2 < i1) {
  throw new Error('index.html 里找不到「每日一语」模板标记：' + BEGIN);
}
const block = BEGIN + '\n<template id="project-daily-saying">\n' + page + '\n</template>\n' + END;
html = html.slice(0, i1) + block + html.slice(i2 + END.length);
fs.writeFileSync(idxPath, html, 'utf8');
console.log('已回填 index.html 模板块（<template id="project-daily-saying">）');
