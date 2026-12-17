from __future__ import annotations

import base64
import hashlib
import shutil
import struct
import subprocess
import sys
import time
import types
import zlib
from typing import TYPE_CHECKING

import pytest

from firebreak import cache, fireos, host, identify, ui
from firebreak.devices import BISCUIT, DEFAULTS, TARGETS
from firebreak.mediatek import fit, gcpu, libusb, usbdl

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterator

ADB_KEY = (
    b"QAAAADMzMzMFAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAPr/////////////////////////////////"
    b"////////////////////////////////////////////////////////////////////////"
    b"////////////////////////////////////////////////////////////////Zf//////"
    b"////////////////////////////////////////////////////////////////////////"
    b"////////////////////////////////////////////////////////////////////////"
    b"//////////////////+bAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAMAAAA="
    b"\n"
)
ADB_KEY_E = 3
ADB_KEY_P = (1 << 1024) - 1
ADB_KEY_Q = (1 << 1024) - 5
DEFINED = {(libusb, "bootrom_seen"), (usbdl, "mediatek_ports")}
EXT4_PACKED = (
    "c-rjU1$>ley0Gz?NkW2$BE<=m1`nAGlVN~DA-FrmEdc@{fg}(lP@EPoF2$k6-QC^Y-QAt$yMyFyx9r*PY|rjF%YFUNKIMVj-S!49",
    "%6Wfpwk8t*wLIi_noN7-i%Vvcse_xzWd8lfEgz12<Dj?aTgD!fDJG`cee=7y_g{bS<DZxC!&lPF7sce*<fKnmzd^a^O8v&B%Nv%o",
    "PIQL6|B_{5KDk~Tv&F^LEuOna`~(RTB~FsmEPs!QK71&4j|7ihOs>BhUnd_AaDD&fTKRf$cay2Jd|&jA{dSK}{q;Tn@HH>_Kl9)D",
    "JDm~l^ZIF&Dj_NTC$h*-P!~C_AAX|7`$GYDPFh^#<8oYGJ~saQk6)f-makgmxV-!34swi-cQ7q7TcjBmIj-&>e~EDWU5`l{n583&",
    "92bvIeLOnQB0sNO<hUmM)W-{@HA}!2IWBU%&42sx<NYm3<zsSO<*fPBpTA=$KLendi~RG<MgCdjl0Z%pzCQp>T%~_k>EBiQccp(o",
    "6*uYMP5O6}{@v&wP$i!9A5Z#^C;i8xe?S#?>EB)YcbER%=^s$VL;ClS{yn6B5BdjGi7)-fm;U2R|MBS`P$hx%pFsLgApIwxe?XOl",
    "(tkqfKcV!Wkp2Nx5=sAwr2j<He<Jz^R7ouTCzk#bOaF=KA5bNU^q)lfPa^#%p?^S?q|$#<=|8FTpOpRqRXnACPwC%N`uC)NK$T?D",
    "e=_Mmne?BG{sC3Kkp91r{=bm^zo36WmE_WYa_K+0^q-vm0aa2+|0$&Z6w-eR`Ug}=DgCFE{!>c-Dd`_jC6)A_O8QSF{imXTK$S10",
    "|1YKgFQxx4=^s!fwe+7_`cEzWr>1{El{C_S8tFfc^q+?Q0aemU|7oTFw9<cC`Ug}=C;g|B{?keS>F6I&CB5{YUiwcj{immYK$Q&A",
    "e+KD4gY=(){sC1oO8*(9|BTXqM*0U-$t3+}lKwME|C#6?P{m97_mcj-q<=5^2UN){{b!c`GfV%O=^s!fi}asG`p+W$XQ6*Um9M1#",
    "ucZI4r2ntzA5bN$^q*Dw&no?ArGG$`uciO5rT?#`|F7vEP{mvN_m=*>rGIbw2UN)>{b!T@vq}Hi=pRreyY!!3`p+)?XQzKal^oK4",
    "4(UIK^q+(N0abEJ|2d`qoYH?z`Uh0WCH?1;{&PwHx#%BICAajSTl&u}{pY5CK$Sewe;(;SkMy61{sC2dq<<gj-$(lQp?^S?ywZPO",
    "=|8XZpO^jtReYs?U+Ldh`uC-OKozU>Z<YS7(!Z7d0ag5@e?RHpPx|+xe?S$R^ly{?ZPLGu{sC3;N&oqz|9sMaKKch#u}lAU>EAB>",
    "+vy)r#b5gOm;U{we}DQ1RB=fE4(Z<^{X6I%P$j?gpI`dVFa77Ie?S$d^zW4ZozlOP{sC1ANdE<-{{qr~0s042DJcCHl>Q4!{{`tE",
    "P^FOcUr72dB>fkne?XOQr2lWE|8J!KZ|EOTrLgp0So$w4{THTxK$RlWe-Y`wi1c5C{sC3KmHxk#{=b#}zomabm7>yrQR%;^^k0<z",
    "0ac1g|HY*LV$y#x`Ug}Akp2Ut{{ZPffc^nhic9~+rT^m6e{uQ;R4F0-myrHTNdG11A5f*F^j}i?FDd<(q<=t_Qqq4Z>A#fpUyA+#",
    "RZ2_$rKSJU(tm0C2UIB|{g;vc%Siua=pRs}tn^=2`Y$W}m!*F|m2%R5IqAQg^k0tt0aeON|K+9s^3s2K`Uh00ApKX6{wqlT73d#O",
    "rK0p-QTnea{a2)aK$S|;e<kU^lJsAR{sC1gOaGOn|H{&TW%>tHsUrPXk^ZYl|5fN8P^GH$Usd|AD*acbe?XOL(tkDSznb)4js5{u",
    "s!RXXrT^;Ee|7o?RH-5T*O2~eNdGnHA5f*H^j}l@uPOc4q<=t_TGD?l>A#lrUyJ?$Rlbw{zmxvIlm5S>e?XPm(tmB~zqa&WoBjb+",
    ">PY`}r2jh7e;xV<RH-Zd*OmV3O8<4~A5f*9^j}Z<uP6Q2qklk^`qF=W>A$}8U!VQ~RT@bD4W$1D(tiW`2UKY&{Wp~U8%qBT=^s#~",
    "k@Vk4`fnutH==()mB!M4W9h%K^xv5N0acnv|4pR-CenWs`Ug~LD*ZQ={+mkwP3a#{B~bbgl>P&y|3LZ&R0)#)gQWi;=|7160acnw",
    "|IMWTX3~E%`Ug~LF8w!`{+mnx&FLRdrG@n0Li%qZ{kNchK$T$WKUn$?mi~k3A5f*G^xsnYZz=t^q<=t_R?>ef>A#iq--`YLRYIiy",
    "5a~Ze`VXOhK$X_ge{1Q#we;Vb{sC1&rT<XrKUDe;rGG$`FzG)``VW)-!{{GSrH%C8M*43f{kNfiK$W)Ae_QFlt@PiP{sC3OrT=j0",
    "KV13`r++||2<bmU`j3$QBj_JcB~tp2l>Q^7|48}=RB0#ux0C+cN&oHWA5f*e^xt0kZ!i6~r++||DCs{+`j3+Sqv#({rGxa}LHh3?",
    "{db^$K$VWte@E%Rqx9dA{sC1wN&lUs|4!0>C;A6e=`8(smi{|S|DEX{P$gRWkCy(UrT=L92UO`I{dbZ6yGZ|C=pRs}tMuPh`tK_J",
    "ccp(omG7nh@1_6mrT_2gA5f*6^xsYT?<W0sqklk^?$UpE>A$=5-<|#eReDJOJ*590(ti*72UO`P{r8mqdrJR3=^s#~m-OFD`tK$E",
    "_o9D5mEO{SZ|T3c^xvEQ0af})|9zzYKGJ_5`Uh0$EB*JC{`*S*ed!-i<p=5i2kHL@>Hi1%2UPh{`u|b-|55t?k^TWy`bq!&r2l@>",
    "e?R&MROv7M_m}?rOaJ}pA5dk0^glrQA0Yh?pnpJ>fztm#>3^W~Kal<bRR&4_gQWjK(*Gd(2UHm>{STJ@2TT8h=^s#Ki1a^1`X3_w",
    "521fRm7k>lpQQhvr2n7jA5dke^gmSkA1eJ1rGG$`VbcFF>3^8?KaBnXRfbFd!=?Y>(*JP!2UHm${g06TM@au8=pRsJr1U>h`X4F%",
    "kEDM<l~L0FDCvKc^goLJ0aZpz|D&b<(bE5D`Ug}QBmIw&{>MoFW9T1HWvui+R{9?+{g0)8K$UUQ|2XM?ob*4A{sC2fmi~X1{(qMK",
    "f2MyxmGRR5c<Fz<^go{d0aYeQ{}ZJD3DW-r`Ug~*DE&{A{wGTR6X_pNWs>wiN&258{ZFEQK$XeT|77WZvh+Wh{sC2{NdHr$|0&Y{",
    "6#55LnJWEHmHwwn|5NE7P-U9*KTZ0dCjC#Ne?XP#(*Jbnf4cNPo&Et;ev$rvk^X;?{(qr=K$Tym|6is5U#0(F=^s#KhV(x}`kx{F",
    "&!B%mm6_82OzD57^gomS0aa#6|Ffk3S<?S3`Ug~*E&b1y{%1@7v*{mDWsdYeNBW;5{m-F)K$W@D|6J*RuJk{b{sC3yN&oYt|9R5?",
    "Jo*PznJ@j%m;UEV|MTe|P-TJizd-t5ApI|(e?XOm(*Hu~f1&ihkp2Nx7D@k$r2j?I|04PaR9P(jFP8onOaF`MA5dk9^uI*<Un2c4",
    "p?^S?rPBXW>3^y8zm)y~RhCKr%cTEh(*H902UJ-u{V$jPmrMW4=^s#Kh4jBd`d=aaub_WGm6g)}O6h;4^uLn+0aaE>|Er|`Rnq?|",
    "`Ug~5E&Z>S{#Q%?tLYz5WsUT|M*3eP{jZ^aK$W%9|61vPt@OW^{sC3iN&oAl|8>&;I{F7xSug#sm;TpF|Lf@=P-TPkzd`!nApLKk",
    "e?XOu(*H*3f1~ujk^TWyHc9`Rr2kFQ|0eneRM{;3Z<hWyOaGhcA5dkB^uI;=-y;2Qp?^S?t<wKi>3^&Azm@(0Rklh0+ob<((*HL4",
    "2UOWE{co54w@d%q=^s#KhxETg`rje_@1TD`m7UW6PU(NA^uLq-0abQM|GT9BUDE$9`Uh0mE&cD7{&!3NyXhZLWsmf~NBZ9*{qLcF",
    "K$X4H|6b{Tuk^o{{sC3?N&ow#|9#T`KKch#*)RR?m;U!l|NH45Q00L1e?a;_ApIYpe?XOk(*Hr}|Dg1Lkp2Nx4oUxqr2j+G{~`JZ",
    "R5>jDAC~?POaF)IA5i6p^nXP9KO+4fp?^S?qtgFT>Hnzof0X_KRgOvj$E5#b(*H5~2UIyO{U4Y9k4yi@=^s$#g!F$x`adE4pP+w0",
    "m6Ou{N$LNj^na560aZ>(|EHw?Q_}w_`Ug}wE&ZRC{!dH)r|BP1<&5-yM*2S^{hy(KK$Wx7|5@q(tn`1D{sC3aN&n}h|8vs+Ir;}w",
    "IWPU6m;TR7|L5r+Q00R3e?j`cApKvUe?XOs(*H&2|DyDNk^TWyE=m8Fr2k9O|0VhdRJknuUzYwaOaGVYA5i6r^nXSAzasr#p?^S?",
    "tJ42f>Hn(qf0h0LRjx_@*QEbz(*HI32UNK({a=^<uS@^e=^s$#hV*|!`oAIl-=Kd$m7CK4P3ixp^na870ab2E|F@+7Thjk6`Uh0G",
    "E&bn?{%=eFx9J~H<&N}!NBX}b{okQ~K$W}F|6S?-uJnJG{sC3)N&okx|9jH^J^BY!xi9_Sm;Ucd|M%%1Q00O2|3LbGApJj}e?XOo",
    "(*Hy0|Dp8%kp2Nx9!dX?r2j|K|0DVbRCz4@KbHO<OaG7QA5i6q^#4Tqe<J-qp?^S?r_%pZ>Hn$p|CIg#Rh~)z&!qon(*HC12UK}3",
    "{XdufpG*JG=^s$#h4lYI`hOw)zo36Wm6y{0OX>fm^#79n0aac}|F5L~SJMA0`Ug~bE&aci{$ES~ujwC9<&E_JM*4pv{lB4qK$W-B",
    "|6A$*t@Qtv{sC2flm35`{(qDHf1`gul^E$iM*5GD{$uDL(8WcLyPSk_lJeaFXkwQB&C<VF`Zv=*pzHVl002OpkG~HX^!9wqkLQ2$",
    "_ap!Azy95#@(0&X?eA`~y!+DQ-5(P?Hph+`|9_L5;^x2p*Z2Bg-e3EVKl`)4=KZ^Mmp}Nry8d~8v*|_rzxLl<<^SW?N3Z`2`<pyX",
    "pW6TZFZ~~X{df7pum9`h!vU`Ezg!#p&jNRosk8h8qj&7Ld+_T&{r_j|zajSbKfa&Z-(pJrU;O?jk(?5r!S8>jN&oq#nm^h9q5oq4",
    "U^!L)E&E$;xyLL0?v~=iw?qVm1c$ck@ZbJxwJQ+Tq-9Xk$cEts!o$KMn?)3e@O}6DUyo1y_<#KM?&JQJKmGo9wfX&*v8S5LzjFU?",
    "-`&#ull%W}?}&~OkwL8+HVY03lI8!)-~U_w;qU*~d?r8t-9P#3pZOo|zxFfP-}Rr|f1UFE*DK$DgYx}1D&K#T^8Gg}-+znp{kJOL",
    "f1C3Cw=3U&hw}Y*D&K#X^8I%!-+zzt{r4*0f1mRG_bcE3fb#thD&PN*^8F7h-~Wj6{f{c&|CsXqk1OB*g!27QD&PN<^8HUM-~WvA",
    "{m&}j|D5vu&nw^mg7W<@D&PN-^8GI>-~Wp8{jVzD|C;jsuPfjGhVuPyD&PN>^8Ifs-~W#C{qHK@|DN*w?<?Q`f%5$yD&PN+^8Ftx",
    "-~Wm7{hun||C#drpDW-0h4TGhD&PN=^8H^c-~WyB{og9z|2O6P$0*<b!+_fTi@WIFzl8GrODf;Ll=A&cE8oA2^8L#y-@lyl{mU!g",
    "zk>4pD=Oc=lJfm4E8oA0^8KqS-@m%@{c9-Szozp2YboFVJLUV=R=$57<@?uFzJERC``1^#e*@+FH&niVBjx)yR=$4|<@+~PzJH+d",
    "{ezV6-%R=b&6V%pLizr|%J*-neE(L;_YYCNe{1FYhbrGcO!@w8l<(hG`TpU`_m5D%f28vL+bQ3_z4HB|l<(g``TiY0ll@J9XMfWl",
    "_BZ`u|Nklf+x!2OfB$u-&*8^E*+2U6|JVAz@bllz^w0hHcmB8h`2TDF{qOJk|Mt^A{+@r>-|~n3WAD+jf1(ffZZ7|sKmIY3-*5Pj",
    "e*Q-Whj#Rd>=606{rr#JKl%U1{(-^ac>{xj+T;xmjR+15`XBqQ_&@Q_KhIC^pWwgfKla}1zwvYa2baInf9ZF(6#r!ZpZIkkJS;4-",
    "S%mx&5c}g_>Yx1m&ySzMKmTt0`1kw&NBj5tH~spb;BS8Xn>KFKxJhtGaAe2--e1f7?lbng{rUGli9Y?$zj%Mx-{nvH_jh^!<-30u",
    "g3J5=Ie>TnyCCuZ!}@pq=YISLd@jHL|0nk!sC@rH%J(0veE%WJ_y0-x{zH}TKTP@l!<FwpLizq9mG3`F`TnDo?>|QQ{$rKzKTi4n",
    "KP%sVyz>1gDBpjg^8F_%-+!|5{ii73f2#8Rrzzimy7K*hQNI7L%J-k4eE*rs_n)PF|Jlm-pQC*LxytvSr+okU%J*NOeE)^Y_g|!Z",
    "|HaDpU!r{frONkTrhNb9%J*NPeE*fo_g|%a|JBO(U!#2gwaWKjr+okQ%J<)(eE*Hg_ur&^|INzx-=ci~t;+Y`rhNbH%J<))eE*%w",
    "_ur*_|J};>-=lp0y~_9Br+okY%J)B@eE);W_dle3|HI1nKcam9qssR`rhNb7%J)B^eE*Zm_dlh4|I^C%KcjsAv&#2Br+ohl%J;vh",
    "eE&<z_rI)s|0~M(zp8xyYs&Y(u6+L+%J;vieE(a@_rI-t|2xX}zpH%zd&>8}uYCUp%J+Y$eE&zv_kXN>|0l}#f2w@{XUg|~u6+L&",
    "%J+Y%eE(OU!Tzy3CNh~VK5=)8#Yeu9&=mXc+e=^x35$r#)hw)CXyE&Q*Quw;-P|O&`MZDrW#V`9E|$RHaMKU(KIUc)YTf4Dzn1UE",
    "cVG9gy!*Ng^m{k!>eei{Sy=z~cXNxz;ei9*{dMA-TZDxK1^P4z4wbJDeE)Ixkl@f(gWiAKJtQo&xlimj$kzwI|9dlsHx3O9YyJLD",
    "8uDQ-A|x#8<J?d0{~pW{?SkL^R}X#v_h^ZT3XX`7d;bp~|M>4Vt!sYw*R@0i2L}Bh-x)V7@y(rr!owmy{CxqRn}mPU{}Y$@{R2?K",
    "mG1(8{sGWG0Qv_&{{ZM80R01?e*p9kfc^o{KY;%fE+2jgaFY{Hj=SmoXFbK2lfd-xa|BH9KHn#aoTR4M&zmuslF9i(PI6Q1=iZo1",
    "DdnV+^QD~Ba?;32D<_?t^l~!D$tWk2>HX(DWtNjg&R24>%K2K3x14NpvdhUKC#RfTa&pVbBPaG#6Y|ROm1C9TC&wlypB%d!e>o00",
    "`Q<p}6p&L;P9Ztp$SEwRh@5Zb6qQp<PJo=^a!SZ4DW{a2(sIhkDJ!R(obqxi$f+o&lAOwNs>rD-r<$DVa%#w_DW{g4@8r~$Q%6o+",
    "IrZe!m(xH_LphD)G?vpuPE$F7a)RVElha&I3pv4ZVm}!y_H&s+<g}I(`*}!Va@xpgD<@n|?B_B?%4sL3y__gH9puD*9#$tgo#jN!",
    "=_04AobTmylN0-?Z$0Gnl+#O2Z#jMB^pz9)`CPG|!xj5^Td|)f75jNwv7eU}`}tV0pMMqm`Bt%?Ulsc~Rm0>Amoq}nNI9eAjFvM-",
    "&R99)<oqmWyqpPgCd!#4XR@3ra;D0eCTF^wU*!BMXNH`aa%RbyEoY9LxpL;onJ;I7oP}~0$yqFCiJYZ!mdRNzXN8=Va#qP%EoY6K",
    "wQ|<USubaUoQ-le$=NJti=3@;w#nHpXNR1fa(2ntEoYCMy>j-+*)QjSoP%->$vG_Nh@7Kxj>$PL=Y*V-a!$!PE$57!vvSVKIWOme",
    "oQrZU$+;}&ikz!*uF1JB=Z2h{a&F1FE$5D$yK?Tyxi9B|oQHBA$$2d2iJYf$p2>MG=Y^b?a$d=KE$5A#w{m`y6B8S~S^gs@vPF<r",
    "+jhZCTX{7J4~q)*Y8KYPt7W^^Z6dtF+6RSu#eO)Xai@-6fnm)PFv~2n%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0Z",
    "GRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0Z",
    "GRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0Z",
    "GRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0Z",
    "GRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0Z",
    "GRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0Z",
    "GRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Ph0ZGRrKp%reU?v&=HfEVIlq%Pg~>",
    "&#dV)l2}e6liA`UUs~SXEfyd7N|JYXS4&_}P#e$pcXKmeUu!bs?)Qapw<S03`BE5ndrIT(pUSv9zBKOnQyX_@nz*~wH?48ErZet-",
    ">5aQBgK^K7(YV_)8Fzm#<L=08-1BEK?#{2`?tZ>mjl1=0<L>8e+-=#6d%o<(-JZj^`{y+7j$Fn)e{SRM%oBIF`T7`lYhL5-=WE<;",
    "R^y(}&$!!d#@#=kad+5_dwzf8?sUZ6^ZDjC?pCL9_bXuBZ3T^czCy;`{*7_>FKpZ$MT~p?Z;iXNXx!cITg<py1B|<0apP_)VcheT",
    "H176N#@)ZPad(t4?)l3acW1e{yT5OF<8G~B-2EyVcUvXnp0BcTw^uRl{#A{;qndHgU){JnYsB3hzBP@zwU%-B`_8!AY8&@_b&R{c",
    "u5tITXWSk2jeGtE#@*R4?w;Sbk#V;+mb>Tsd+bl251qg7Kk@JSPb&8tE(y%Rp%KA>K|YZkB2553Gw=IOz;^_oko=aO_yM*3`_Vt3",
    "wtpM_18V!vNB@A@{_XS+sO{gM{sFc9JLn%!+kbxg2h{fOq<=tb|5ji62h{e@`+tDm{(1io(Az)n{{edY=lwrGZ~wgi2k7me_x}LB",
    "{qz1GptpbC{{!^)&-;IX+W!4`{}0gHKkxqmdi&@7KR|E)y#EL2?VtDm0KNV5{vV*Xf8PHC^!CsDe}LZpdH)a4+duFB0c!iV@%|s6",
    "w}0OM1N8RK`+tDm{(1io(Az)n{{edY=lwrGZ~wgi2k7me_x}LB{qz1GptpbC{{z(apO5$d0KNV5{vV*Xf8PHC^!CsDe}LZpdH)a4",
    "+duFB0ebuA{Xal&|GfVP=<T2P{{X%H^Zp;8wtqYC{{edY=lwrGZ~wgi2k7me_x}LB{qz1GptpbC{{!^)&-;IX-u`+25765`@BaaM",
    "`{(^XKyCm2y#EL2?VtDm0KNV5{vV*Xf8PHC^!CsDe}LZpdH)a4+duFB0ebuA{Xal04>_JD(;oTalG$YH;AS$JfB$jIha=xO=<WHI",
    "vBzYJiK%wq{BG|3*Wdg2=Oz5`mGtsOF*!Cl>C@G3P%gSszp?4^h9#{NogwePWSN*xt{2B_adCBv=k5_dLBd3dlO#3E-(#W=ABx>0",
    "!DAPb>+i<b$;Sg+-+#GQzFyqjWa=#67rkS@-Q!b#ea}C9%}f5z{CECNXT<xwej24pNJ{^SEb<f7MULx-pQ!QvP{5s&78m)r99Nf*",
    "jsO1RmnWI!s}?yf@4mT%9OL61OpDAGX~sp4tNX`aBHVu0W6}m@>Bu6-#p6>Sj}ElR&np)>t_eT&@j_|M60k*%iyUwB-+ugfe@jyN",
    "m>gF*YyR}-?-<I@0000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000RAin005{n",
    "t-Jgtz|~|L^!9wqkLUgG49q6WyDvT7{V~B~bL?0gvz*s1fBp9#UVrm-<FEhk@mKbLqkR9j%J=_G`TjA=_y5B;DBOQXeBJx+RKEW%",
    "<@@hezW*NO`|nl0|32mW?^nM60p<H2RKEWq<@+C2zW)*B`yW-l|1stJA6LHr3FZ5rRKEWy<@=vjzW*8J`=3?5|2gIRpI5&B1?Br+",
    "RKEWu<@;Y&zW){F`(IVQ|25_NUst~W4dwgaRKEW$<@?`OzW*KN``=Z*|2^gV-&el>1LgZaRKEWs<@-NYzW)>D`#)8_|1;(LKUcp0",
    "3+4O2RKEW!<@>)@zW-b0`~RkV{}|=_n-b{Wzj#93`<GC@e@W&0mr}leY32KuQNDj!<@=XYzJGb;`&UrDe?{f{S5m%zW##)<QNDjw",
    "<@;AtzJGP)``1vue@*54*HXU!cgpv#t$hDF%J;9UeE)jN_ph&f{|3tUZ}=JPf48Xo!S_@9TTE&Hw7)s-&)b>M_<o2zof4YfeSgK?",
    "hs)jN!+l=D|NB4wuBLzP$G`Ds^7H?n-M@+Q{hKP^KT!GpLCW`UrhNbA%J*-feE(qO`?plSe=FtthbZ5_wetN#mG2*>eE&Ae_iw9w",
    "|8V8|M=0MvQu+Svl<(hO`TkML_wS&5|BlM{@2q_PXyyBNQNDjy<@<lHeE)9B_wTNJ{~pTs@2PzMUds3Ht$hDJ%J=W9eE%Pm@BgFn",
    "{rf53zrXVR2Pofvpz{3(Dc^sv^8JS>-~T7&`wvyV|1jnIk5In<Nag#FQojFa<@=9OzW-R|`;Sw;|If<zAFq7>3Cj1MsC@rP%J-kF",
    "eE%uR_n)eK|7ptipRRoWUzG3vtMdJ4DBpjk^8IHi-+#99{pTp(f3EWV=PTcTf%5$qD&K#R^8FVp-+zhn{g*1=f0^?Amn+|Yh4TGZ",
    "D&K#V^8HsU-+ztr{nskrf1UFE*DK$DgYx}1D&K#T^8Gg}-+znp{kJOLf1C3Cw=3U&m-790E8l;Q^8NQJ-+!O-{r4;1|A6xS4=UgP",
    "kn;TxE8qW!^8Jr0-~X8M{f{f(|Ag}WPb%O4l=A&gE8qW&^8L>$-~XKQ{m(1k|AO-UFDl>vlJfnpDBu68^8K$V-~YPu{ckAW|EBW&",
    "Zz<pZw(|Y&DBu6C^8N2A-~Yby{U0db|Dp2zA1UAevGV<&DBu67^8KGF-~YMt{a+~G|E2Q%Un$@JwetPnDBu4#<@?7d-`|u-_x=IO",
    "_b;w|{}RggFR6V0Qp)!)t$hD7%J(m;eE)LF_b;z}{|d_YulO14@9UpGfeC<0zWz@72ekI@@TGr1ZU0vK2h{fONB@A@{%!ORsO>)=",
    "{R3+Ix6?nMwts*62h{fOpnpJZ|GfVP=<T2P{{Xf9=jZ)DKyUxN{|D&ppZEU&t(ur(|7VO`&CPuC+nO5pe1XQ@9%S78n;CaUbK{=B",
    "g>iQV$K9R2EseXim2vkAG48h3#ywxCakqyVcmFoV-O<*#=MOjT&WMk9tFLdQaksWJ?tbl!yDiGN=j&kH?H!G~e<$Pa=xp5cM;mu%",
    "m$<vtx2titesA3Ux*2y{cjKO~hjF*}H17VrjJu<^anIk!xI6pGy|^Xz?&r(TWc+jg{OA2&KyUxN{|o5tpZ9+Oz5Vn4FQB)7-v0&k",
    "_RssjfZqOj{})i(zmxZW0loe6{x6`nf8PHE^!CsDe}LZpdH)a4+duFB0ebuA{Xal&|GfVP=<T2P{{X%H^Zp;8mDQK`{{X%H^Zp;8",
    "w}0OM1N8RK`+tDm{(1io(Az)n{{edY=lwrGZ~wgi2k7me_x}LB{qz1GptgT2@BaaM`{(^XKyUxN{|D&ppZEU&z5Vn4AE38?-v0yi",
    "_Rsr&fZqOj{}0gHKkxqmdi&@7KR|8&e!Tw&X!WC<L?*MvN4~VkdE#QR`1tVs0%#B!9NLlJ0026500000005u8jsO4v007{#m)pDI",
    ");0TAR7-!m>BX&E?>T2)2u`(hSD|>jGu*u!-}U0j1zS2*u36|@!|PFzQwAjZd3={X@sqb0+937DGF^rbaGA7ZMeov)c>^cCE!gkI",
    "nU4LURz6+q-g#f><Lh<3A7{DRr{?!>tM}>FfBwqC)$7k4yQBB|I@YYuFLsY^QRmF-oiFC+&U(UUR`VSxs$`h>+{KYU*|C+0Pxw}=",
    "=$o-crLBvvwGaNX?9@AtCagFY*?MBTJeFGxZ*HnsHSM1C`{x#J7x`pE{iM0pC)jjucHOUQyYy+*Zs_)=Zr;~-4^NmSH0q_R$Nc{H",
    "g1&j(Kl`|ny-!xX_N2q8j9ZTO@S6RkW%r`<92=i*D!H?o+mKd!M)-VD)$jO(-J>>)PP`;Xbw`mmy({+{^wW#N9$gB!wm8^+{qlG*",
    "^~ZTfkE>EG)uEXMvrT)^e*U)f-;HVbs7<8~X%aamG+b)RlkIHF`LkWzIwjj0**16Aigm*uM5f!(yH4nh#ASP&i)x(2|7oj3y{4vG",
    "J8bKa@;5t$Zg9y^GIO4Q8{ceyae1x%Y^`Li3(xD9B-^$M-B*^aWXkBhrf4#owdB=m;U0?~R$O#+Yl5mt>`~QyPu?z-cU9tM$HylK",
    "X;psl+cCe~EqC<$dA~*Nn0~6{+8n8qeVg>k(5STypZFim7}Y01hE-v;0)|ztc_~-W{bJe6bSz)DNvmmL-xq7@S^Zi6g8kP#eO9Pd",
    "o5^{+W)Izbuy%Ft?tVX<S~qY+&)zroKU{FS|Hw3jviDw)bKU9hUuK(@reM!P^X7$T%@zIYn2mj+X8zP+(B;<^8=U^8!~DGEybHJO",
    "n54&uBR+F_-+fwP*@z3SmLe?+PN@5J&%9rj-2H2hV{^(CtheoS)RDkkDNTVbmjBpoMd-4hCT7pGZuYZLsS8ipyg$$O>_>e1Hm&ty",
    "`MgAFQua7C$+J^biOoKVE|^#COPB1@S0~-GI$fXEh$^+~=8VS4@9e#^q-43R+jlNG`|XuFE&Zl78+55+bg^D*&$K_4(!6_O#nDAB",
    "zKZtR`egJk`xh)<TeI+YX@B{x!Zq*b%NM&(Z*(<z_iFazDJ)HsbsxLG>b#Kkp6BC@3ZGpqL5f@zlP321^2m|y;{rC{JAAK9(dcq(",
    "k8V#=Z@$SCl&5oo`Q6`E@g9D+$(@w}-KSMZ-sk&>8eXZs-Z!A-xUpA%c+zI?*ymNPkx$nJ%*>i{>Dc@gu7-T~tXbX*Ns8<p@71ta",
    "t)_d1W=eJ9a-QnZCj(BVK2t5_U3=B_yRMdb+&lNLv*T5%(WOj^MWugyJ-Es00sh}?U6C)9eXwsts?*Oprl@-^yDi7?;whRA-;=FJ",
    "!@f5cb}usZX6HqT>pkt3d`^)yY3IGXSv6rhN3J*1W|d7k-IlQD>}#jO=3h8^?Ua3No1?B%+D5J@@AYL4w}Xk6RnC(xqNQ7tLg~Ie",
    "T%vP}VGq4q7j$**T74ok!RhPcYI$bc8v0#H|GG1hnMPa;@9Df*blEr6PSriu^M|Nx-BP{zq4L}>AJu=nZPJ2Sji%kP?>w?Rd~ieW",
    "z@xK^r}{bJwHHkbS7_Vet1LZZBCae8uF&|wzNyw8znm*#%5-*C&WZtpYA4?~&Hj}~pVL3u2X3uD&^=~RvU96?<&Jst;ORnV_{!uh",
    "yjm_Q5E(W0#^_Wb)^rb}YOV~e@@9Ox3)jydSwFl%;j^2YTs7TE^xFpC)sGiUc9vdnyx`B_nf*5$Dj5)6?(l=v)?8lYS53Rn$ZLxG",
    "S0h>n9y;=-x!)fDmRmaY-C-V^tNOP|mxk2JI<{lc66wlR^U3_hx4Gsdxl*}hh2f2Mnx9>3Q~LC;!KWJR{Bq+^>x`nV8=4QSkSbqC",
    "@8VUvby+^Ot;gA3{mMG)Z#;VORpV*_cP@HOS+Z<aqWbob-4%bCG|i>J;1~Vv-u`)?xHJvEwf#n&$HSWTS$aNV#*r80`(8d=@4jcE",
    "<6XKOoLatI$i%=>4;FZRIXS$~j6~hjCqERw^bpTVwF1v}jlOVwMDQ2&-KJkHox|K{=%v@cuA1BB(f0*cO<zCp^s8B$#!O3l!@A8`",
    "|7fwv#YT;Nb#<gijN9E-jVnIc-L2N~oSizgY+Jze&9)=X6xjz>&Xzmb<FoGJwI)>RY<ZgX=<B4@e_q%#byTN`Ay=2BO&4!tc;&9~",
    "wx`^7V*30?(T}(FI`sBl$*Qv(oU~6_H@?tMr;|-C7PYKi*-kIACBKpG+M^U@zV1@__3_n(pHy#fVwx>sxsZn)tg9m9Ey>?6-Oc5-",
    "?k>HwvqhR?iE|w-c00>G&t;F223{zi)wRs8=1pH6zu#bun}77t2IY&U4hT4u`F@^WH}mZ+Iwt-3)R!jRE9a8C_~5(I;kmy)oVc4Q",
    "S;eaB%N8l$_fGR%&(lYlrqt?kDudgN2kY~W=`(K3lc;j5YMd>Wvv13a-p_XqYhEklaQ7d=C+|2t@%ZJoUAlLE{nMFE+jDIjGi2J^",
    "jLp58-ME>v{Os2gyN2cMHK;{_-Id!d&zNWa>#B98%-UGG&#l)(LOS^L{qF9NY*js9B~Gw)Mu)x$Z={a=(NcZMft%f95^m3Ny4&<e",
    "T?4{zPKw<2%YxF!LKn8nyzoHJ=;fhBc3-`1I#KoFH@~c$7LY2)z2>lP7wbiroZ{t|WmJo<l{>GttQ+;X^h49hvAfsKFH!qy@$~(I",
    "M)pqYzRn}z_B%bY)xPYRsLrAjrG~s2^L4Sb6OX;vmhsK&`{#NUOFygr^N#xxhg~Ya!qU}!#PpJpXRX_wyLBsZyTY)H(HHw}%)hfm",
    "pP5y?>Mxu1a>t<`5;v>fV))2>9`Wl099f-fUH09Hd*-h9BuBL-o0BEqw9}S;<nG2JLNaBxY<9cTrB<80Ii?NI^ra>8%<+r6*6%K~",
    "GjH>P8FN~4_XuiJb<xIh-AtW>ODs>`vA84K`eZ96`30sg)H~go8%Gw0Y+c_WVc!!kyF_NMGOykhYm=W7_v_@5Yg?%mZzf+Iy6@$X",
    "+J(0-8ui=NLNBgGRm|YIt=8idxppq`X?!pA)Pp*UzA3Qz%Ppr<<_ycZV*l|`TW%E}pVK{F?^IPf94oT5=j~1_4`+#gY`dj>sgo<`",
    "ln9T0QTSDjrl-H{S}3&Dn_hiOE=}^y^y`tAs@9(}K40}CXOm^`*e=7`ovB9rcB=Z*Y~F5Jise|-ZKuoXT}Mt%59qo0n?0UBg91}u",
    "UOdvfLFQ!xQzTqCcwP#(fLRY>_MR=>>dcb^r(dm1x-d)i<g>h1)tY+isoTp5tHa972&j<tb@G=s_iAUm9`83K)wLhmj!)FGN8Ojv",
    "B`%geddj0&;U~{$-94XT$%PjsDwXygT4=`bQ5)k&UmyI<g5<AW6iGVm$EDRSopLRcJ5}1fp)2nWNSbItl4^|}ZK=Nddd^FoO>+t_",
    "EuZL$XSQn#ch;IXJ&W(xk4Ln6@t{<S6U&k(c+~UWA?My_=9|B*Taf9bZ=tNU29}+cC6lRc$KB_Kt$4m6^wFGV3%0lR>pUjnRCMZx",
    "E&JZu=zpa1!P|*@-RlxixM7+;1G`@vkRoDllRd?Y);ZR(Zq{g@8X-O#J0|axY<%YZdrtT7ykus|vsdza`!4#m?xY5}-Rl<a{{7e+",
    "uMRdYU$INjz>q`zYNrdgudOobRY;j-QDX~-muXSH>-vr18Rlk6m9J)-^^sGi-|O?jvv%V4?H)W$)^&9=Z};^HW6U|`|CDsm!$~^^",
    "-ru!qO1JGlS3m0V%<^Nr`8ST9`u2K;0;9&*lXzM#*YDK!(A(KXt88eTXU?YhtrO1nbUi!S^U<6GC64ai(r!qa?WPO^ia#uJ!S8vx",
    "MH@y|ZrZ)XzzLH=H`R#>eC+La{c7N~$(J|oPH`@Cz`f@So+eAQdqcK172br@sd%l&?X+iWwoQ{N^b3o_=eq;V>;c^eR13P8Bg@V)",
    "1+&cvs8Kb;a%W_g(A3#~PGQgN68?13>l3MxZFZC&UA08XUoBr%dwBVa-lyDd6!BW@dE)4XC)G2$UCc9VZPoC_S6v^LTyY?(Nv-qV",
    "Zs{IeEo$00ZF{Emn@e~$j+f%Q9@);#xxHg(jvndTbl&0JA#1>!sdER8nQBXSVeiKB#rK`~Wonc5dFCFyc`<Ntn>68<N)JAMtZcQL",
    "C(@T|n!e}q)P-Lc?pJtRo=0WkRo|Co#>f;gkG@_Pa47qw+=U7k>lv_b(=xw2bx!wty7Sqw@{tXboga6t*`$p%ua93?V{ZK!iLTz5",
    "xYJ`!{5IWsB^ew2>(RTx<5u1Lq5btzw>LDZ;}zs{-#04T=J5q>1FmhET6WCqRw?dhZ8kf9`OP8o?p=Ab$}8#Axm~B0a=Gy$y3Oe`",
    "gANS%Y1OWV`}>%d#J|zKlTWz<nMZcm5qaxm#W58lE9altGx3D_$4*2}Y#uV|>shPEv~>1vS*+zTXZfd77T#`gD(#@<x2NvTI(lV+",
    "c`3h6Ha5m(#qBXK9*%yoCQa$ubDx_N6kD+KdX1p1wnit5ULM;0!I6WW!`rRsKJ`+)tnQW5Wj=W__r=WP&eYuZ%F<|lUH^q?yw6-N",
    "*tUFN&cL(bRabp``>R_+_S8Fkt-f2<W+|UHU6pRjf*%(i8gesg)~izItB)*SG^Wa%`yM{!XF5kV$kL+hzD#G{&U<-q$I6LC+$Rp+",
    "w|x8Im_mbmqKD@hyy;1oMu*q9U0t{?zIXgt6OMODJfQE%&N=7z+F8C&aNpmGJa=@gR<T5*BZmgIuM>Z9|0iF6Z{3$=`kQuL1~;3$",
    "d)v)&*QP$seWk5$b=O0U#=UCQzESYZOc#nS|NhybLFYnBc@(}pqt~HUwYUAew9u@R4;uuQnIG)ypLRgJWScU~>XG!w_|8k-e6xQ*",
    "rW3CA3h_susMl!G#%*~YW$B#p*~TRSm1-0$vwd=#w<GtDIC!H)jy+!Ou9QzXJZA4$N3xK<gWmLf*tN@@5<M~{y14&snX{fJpVY}&",
    "cge!Fbz-h~XZKl<xy9_l?bnW*Giy!MiKmHYRL?!5%*ByUDkjb2I`>KC76m7l+1JD;P04BBd6!9Dsq*FWm4}@lv8O_fjy{<RJ-PU3",
    "K#{Ph&54h%`MO1kCDV@=nR2dN6PJjQk89m-{r0eT^!TEo1JYzaw5Cp}9O+)<@?RR({@2puQdGZjaf>7J_{~YC^6eHz*oNI5oMUFo",
    "<4qdW-m&qX+vW1D%w^Z*^~-oF#M&e4v;!H;c^okzi9-9HJeBpBpNC7;1h>1ddN6y;S1$9erKoagX5*>x7EjCkW2KR0*VXXpSSmdI",
    "(IWMW+v@ZW+;VZpg#*7vcdBrHdHY8NVlrJYcYAqn(6bud-M3xJ64vuXlE578#(mYk(fHk8Hcps3ep<(&BQ+;PxAMG~{Ke9JZ<EbU",
    "Ffc{lgmV^s@0&hibl~XxjW&LpZjZ;d)f48Q%5P~MK5WIyc3CZD);6mBZ1CVV1E&qz|AT+B<~imrc-A0Q)mJ@C{wD@_EIm8ybabBt",
    "$9kP#oT@<kd=>9TU#<L|W%!OV(*kNIw%&ZSZB$G$w|>VSM`!GGy_d7lzWFid*Nn3DU-Vm_iG_-+?G=44U_)rtjm<aRPgSo?@qOpL",
    "m)EN={~u7AsTqC?&NF|_sKyrutV>z)Y(?jSuyNmJin#W~?7ZNUs$`cWr@rfvG__-)pZkbb0rSc?tkGxh-Q17P{c>{q{Jkxbt$C4b",
    "@$qu6dQ_}?x5UQa^rn5QmLK{yLHy?Z?o9M6mMi{<vS-f}_p0zR<KCUAI-feYctqJ!MfMgtG1hD0m~*Ksf0KEdSC(;Y+pnnDr_qA2",
    "{Udv%Ik5NOo2Oq@iD<fOa-hlYaZtTQez}IEY*A=urc)lLyu)9Itg!4W=(tg`fyrdKWj2{i=D+j#0cP_Sm)I{0$!Xj;_CK-T_Cwsa",
    "HE9z29{_(vlfR(xUl14^o;NTks7>DB(1_r`AfLz%k$ECpG?qU!ZWR=fr*&9(Q0&)3<qtu5B7!?acFfbHW2AgUz9~2~EHEffEBUh{",
    "_yGj|14RTy=4lrk$fp1U3Jo>=@qhm#k?H;a{>QL)cUN;0UtjBR<8B*a-0dTcyJM7bcaDy`TdiY^yKSs-w~sUKj-QRYb9~(0&pN@l",
    "+a?-!`y}J;m~7mgQ{wJ6>r~@zn`YeY(~Z017vt{yHSV6zI>WfzW*T?<EaUE&ZQPx6;_i0qT;pz=XWZ@cjk{xkad$3^yZc)g8F$-a",
    "<8EJK+#O4eyK`CG-C<pB+-)n2yM3i`cdRn*&ed`E{MI$b-L}@a+t(R)$9m)L+z@wnS~nVZ+a}{~-)!6+Ta3GN>&Ls**SgKP+qN5b",
    "`wrvo*lFCIyW;Lv>u%$2+hg4AdyTtepK*8YkGuO>4;XjbLE~;eWZWHxjl1(m+}&n9YTRwdjJy4~ad(_B?#`2O_k7k<#@%+>xZBSd",
    "cgI=d?mQQFw_DE}ciRQyZog>U9hZ!|^K#tX-+INk+pfyp^Znia?*H!y32WNQOCt9QYvvUZ6&w-a)wD%WP(%>FBLF`C=MEqGx6wbK",
    "wtqYQ18Vzs&_AHIe<%F|TKl*1{14FEKhOUFz5Vn25765`&;J0u{qy_}P}{#B&;J0u{qy_}(Az)H{{X%H^ZXCc+dt3$0JZ(wc>V|I",
    "?Vsm=fZqOj{s-vopXYyo-u`+12dM2oAJ6{)z5Vn25765`&;J0u{qy_}(Az)H{{Xf9+j;&6=<T29e}LZpdHx6J?Vsm=fZqOj{s*Y-",
    "-=F7yfZqOj{s-vopXYyo-u`+12k7me=YN3O{vAC31N8RK^FKgu|2+Q#^!Cs5KR|E)JpTjK_Me~Ue}LZpdHx6J?Vsm=fZqOj{s-vo",
    "pXYyo+Wwt9{{!^)&+|V(Z~r|11N8RK^FKgu|2+Q#wDxcH<@q0=w|}1h0ebuA`5&OSf1dvVdi&@3AE35>E6@J`z5Vn25765`&;J0u",
    "{qy_}(Az)H{{Xf9`|<n_(Az)H{{X%H^ZXCc+dt3$0KNV5{0~suzm4aAfZqOj{s-vopXYyo-u`+12k7me=YN3O{`2wt5765`&;J0u",
    "{qy_}(Az)H{{X%H^ZXA`+rORXe}LZpdHx6J?Vsm=fZqOj{s-vopXYyo+W!4{{s-vopXYyo-u`+12k3K6P9l@5xrx=^aoxB(Z^Ydl",
    ")|<xNcFVZiZyR^V9pmo28+Xrdy=UBQ_l>*#fpK>{H15tvad)Tnv2nLOG4A%K#@+GExI3SJy!-iDUl@1WOXF^TW!xRFjl1(r+}&z@",
    "Yus(W8Fzb(ad()^ad)RV?(S!`7<ZeCaksk~cZZvCcgBmm+pO-!-R5E3?eUGfBY|;uCXBo1vnDd`w#3HWp2WC2k{WlXXWZRxO=jF}",
    "Ul@0La^vnuVceZ5<L>^}RL0%*rE#~XHtvoz#@(4V?(VRrGw!zZ#@(L5xH~c$cW0)!dw#2zakphQ?)EIk-SL%icV>;dJFQ<Ecbm6y",
    "w`Vi%j_k(Wnd9T#=4;Jq+-<pxyFIsYcjPhdPM^5D)tcA1+kB0?-D=z&e#YHti@W<-^BH%W-MHKRjl08P+@1O3?($z`+-(Kq?)m<1",
    "|NTGzdHxUR{rx}B{{glAJ9z#N=<T29|A5~9dHxUR?Vsm=fZqOj{s*Y-KR?g^0KNV5{14FEKhOUFz5Vn25765`&;J0m{X2R72k7me",
    "=YN3S{(1ff=<T29e}LZpdHx4z?cdLr=YN3S{(1ff=<T29e}LZpdHx6J?Vsm=fZG18JpTjq_RsS_KyUv%{{!^)&+|V(Z~r|11Jw5K",
    "$MZixZ~r|11N8RK^FKgu|2+Q#^!Cs5KR|8&HlF_h`osXhNBsH#s4=a($>b`X4|;pP<;U~Be6z{&?n{q%e@yV${BG_evz$ta{`&7f",
    "y#D6v#$W&6<FD*rS^54|l<!|v`To_E?_XW{{xy{EUsL)1wUqDwo$~$bDBr)X^8M>6-@m@{{TnFXzoGK|8!6wvvGV<!DBr)S^8Evq",
    "?;oUm|7ObfZ?1g*7RvVzR=$5r<@>i%zJG}F{aY*FKUDetVaoS!qkR9i%J&afzJH|h{o5(uzrFJPqm=L8LHYh2mG9q4`Tm`i?;ovv",
    "|1Qe+@2Y(N@0IW0P5J)amG9p}`TjkX@83)L{=Jp&-$(iWeU<P3gYx}<RK9;d<@@(nzW)H_`wvpS|6t|&4^h7VPs;Zns(k-p%J(0x",
    "eE$*3_aCWz|53{KAFX`<G0OKJt9<`)%J=_S`TpaT?>|BL{u7n&KS}xila=p3Mfv_ymG3`I`To<D@BfSP{bwlOf2Q*NXDQ!*w(|Yw",
    "DBpjs^8M#2-+#XH{TC?Tf1&dI7b)L=vGV<wDBpjn^8J@7-+#IC{Z}a8f2H#MS1I3rwetPfDBpjr^8ME--+#UG{WmDzf0Oe4H!I(N",
    "i}L-qD&K#b^8L3f-+zbl{dX$gf0y$8cPrn2kMjNZD&K#f^8NQK-~WK}{SPYN|B&+i4=dmQi1Pi9D&PN@^8Jr1-~WX2{ZA_2|I}x)",
    "f9#5%+TZkt{Y`(^|9{H=_Wl3>00000000000000000000000000000000000000000000000000007|6HWYM@HpTs`ja@%p%_iet",
    "fcyvP)75WKF1k{`vFY-LC9M;k;qT1>0000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000007`K<srw@WZENNTr!(X9o$SN^Y1@y`EcYL2faPtGWM8E",
    "F)`Kdo8Qg7|N46$|Gb1BzLH+PC?>}yCw;p54a!AV>NhrB-ms)~qBG?Emn;+W$@SuxEiSHZ@!UP)CrFqmagwBF`Fl+C;X|=|BzWv%",
    "a{b--I{A2j>-#U)%GZm#n@pYM`=WR3w|ji*ukZPXuX)M;ng7n;>5O=v*H5EV2}$Wckwt!jy2x?;@DnxO9}2j0(&8c?m*eX4vGL!3",
    "{PHBTeAOby<=r=TkYjwjgK3f3BF(tSadrRrON86+dQ95DEFD?oxOjZ(<I#Z@`FZ6c$2H-nK3*uTSpv4magpO~{@afq?{7&eACu!M",
    "XU(7f{2fF282|tP0000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000Pz3XyAvQu@3IWwZ}-d|*<ILpp^_l$g?J3<?ytZ8x+OqJ!WkeyI0Ff6lHFvJO%|9y7P8y~luJdt@WK<kQ1Mnk",
    "@r;W1fq0?BTNE|k8kcXglkE-JEN_)X74ZIksjuei>1UGc);!Zw|9Yw#000000000000000000000000000000000000000000000",
    "0Pg58P?n#7000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000002MhjSPx%TGW600000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000fLbou",
    "f8f%qc1@aQ*MYse*00;QzP{_yEB5SJ-?Po%4OHoWtN&28|DFCr+5Ru|AFB3$I@W(E+kfYOP`Cfi|DbOFo&Q1I{yYDJvi)zJ|3TgU",
    "JO6{a{dfKcb^Gu959;>c`5%<+|IGOx)a}3XKd9S(=YLSQ|IYuQZvUPCLD~Ly&i|lp|DFFq-TpiOgS!29{s(pY@B9zS_J8jD59;>c",
    "`5)Bnzw<w++kfYOP`Cfi|DbID7ta5nZvUPCLEZj4|AV^ycm4-;`|tb@s`kGbIsb#Y{dfKcb^Gu959;>c`5)Bnzw<vR+yAliKd9S(",
    "=YLSQ|IYuQZvUPCLEZj4|AVsqpE&=6y8U<l2X*`J{158(-}xWZ?Z5LsDBJ(W`5)Bnzw<w++kfYOP|tk_5j$daa7oj2XD;s-_d9k!",
    "9p8U>-#lP>-=4L+?;g0kUz~mHz8#;lyl>83-nS20-gggP-Y*_<?0z<W=<>dK*z&%8`0~CxZ+X9X#IgHs{K(~f^Qh&0d;apid-U>t",
    "@t9-x^YLSs_ss>%`}T3m`|k0}`^6KE-7m&ZT;4ZNTHd!$Ufy>X_V=$I-g>|A9mq$+>%a4VsM~+%|4_F7Q|JFsxBt%np`fk(b!x=B",
    "`Va3LL>$}{F*yGD;l|Z}^0l|T_sSzz#Nopid|+^E?&#yAZu`3J8xKzJKb+lPO@Ez!+C>+icj)|AzTvbp4(z<}&^^xhi2Pv=pYV@&",
    "%wV{(x@q&4t*30;zT+-;-8s1ROzx;7e~xW8uf*zc@ptskpR;=O<J<ek=WdC(zW=+p;mGH=p6I`S>g^uw>i-$s$^Yq_H-CJ68{KWY",
    "Dt#;(_TQi@{k6LBjk@`E4S4^1hAaK^{k6JsTgQ)o{-!q$`iH~*TDkSp2m5RJ{K0tZVAywNrN36U-1Z}4({X*=dGVm{(XhW(ww~zu",
    "LzfNv@2i#mTHSu4=g++RpfB*SzgGI|UV{&P{@t${?(CoIuhsr~+a13C#@G1{0000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000DwC>43y<3AOHXW0000000000",
    "00000000000000000000000000000000000000000000000000000000000000000Ky8=oKXB<)yP9dc>%iV!>(}jDU*C1<6?^uq",
    "@7d<>2CDSG(|;)2|AqcT)&93*{fDysZ}cC^_TTv*)a}3XKd9S(=YLSP|1;-*P`Cfi|DbOFo&Q1I{yYDJy8U<l2W9);Isb#Y{dfKc",
    "b^Gu959;>c`5)Bnzw<vR+yA-qKd9S(=YLSQ|IYuQZvUPCLEZj4|AVsqUpW7Ry8U<l2X*`J{158(-}xWZ?Z5LssOKqzh#fH)-lxAG",
    "#*zEs@IL*6r}m$}cieMu&F-uBtR2|9wtH>wzWsaFuDxRSwQKv<*Y+Q{=JK`CXdD-%a+A0?m22W@soXT4p31ecJC&QoC8=B&m!@*_",
    "xGa@h#GXuUJc_-k+&C^z<tA}OD%ZrmRBjqqrgCjumCDUxe=66-)v4S(u1Vz<aUheMjN%!o+&G?@%1z=~sazB5soXTKP379?JM5Jn",
    "it1mR^&iUiztMjv+yANlL)ref`VVFMKhu9G+y74gp=|%>`VVFMztDfE+W+xL|DkOE?f;-||Ly;vZvXB7pl<)||DbOF?f;-||Ly;v",
    "ZvXB7pl<)||DbOF?f;-`|0ni;P`Cf~e^9so_J2^f|Mq`SxBvEkP`Cf~e^Ax4Q|}Wpi|3?rU0j#S&EsGyw}|Iva?L27m&%Rf`c!Tb",
    "hf=vFo}bE1;{~Z)8!t@dX7Qp_u8S9^a`SjeDz}K2W^&U}yeyR)#|^36Bwn7%HSvm6ZW>>b%C+&OsoX4HnaXwXs#I<suTJF_@tQt&",
    ")`!crqm#V;+y6q{-~a7@p>F@}f1z&w?SG+c{~P;XsM~-0U#Q!E`(LQrfBRpk+kg9CsM~-0U#Q!E`#-4LfBQeE+kg8%sM~-0KPcP(",
    "sr?_+?Z5pW)a}3hAJpx?{U6lrzx^N7?Z5pW)a}3hAJpx?{U6lrzx^N7?Z5pWl<j|O{|8mQHuF9s?Kr+Hm7Bzur*chvMJhLq*QIi8",
    "d}S&(i`S=eU3^t4H;=DQ<reWZncQp?Uz^H}<LgqnNxUJIYvSuuxoLbuD%Zw0rgF3Rrc|zrZ%*ar@y1kc5#N%@b))#!RBjyKmdZ`y",
    "+f%tFz9W^J#&>4k|EFtD^7?Q83w3}0xBrE@{kQ*xy8XBRg}VK>|Ao5!xBrE@{kQ*xy8XBRg}VK>|An&spV|LH-TvGELEZk_|3TgU",
    "+y6n`{@edS-TvGELEZk_|3TgU+y6n`{@edS-TvGELD~Ly_J2^f|Mq`SxBvEkP`Cf~e^9so_J2^f|Mq`S)tgf9Gct=er*d6<S1LD;",
    "?@r|w@jaQ`d=%fC%8lduQn^XIC6#O9`%}4T{6H$##t)`)vv_MN*ToN|a`X7%RBjPJlF2Pb@uR8SIDRaZo5YW&a!ve1DmRUvOy%16",
    "sZ?$jZ%gI6czY^0k9VYUi}>lp`~Qqbqm#V;+y6q{-~a7@p>F@}f1z&w?SG+c|L69<P`Cf~zfiaT_P<cK|MtI7xBvFPP`Cf~zfiaT",
    "_J2^f|Mq`SxBvEkP`Cf~e^9pn3;RE)+kg8%sM~-0Kd9S(`#-4LfBQeE+kg8%sM~-0Kd9S(`#-4LfBQeE+kg8%sA@d2|AVT2Ch<Na",
    "<Iy<YnaWM#XH&T*elC@p#?Pm6ZTvziH;Z3P<+}K#RBj$OrgDq;<xFloieE|P#__AE+$7$W$~Ez8soXSvJ(X+YH&VG-{AMcG#c!o@",
    "^Z4ylZV|te$xTM_yQ$nbelL}q#P6qaO}smmo5mkx-v4LP-f920-Mk|nciiLtUl&i`e)Qv!>v{eCaO3{<{r$?u{agC`)s6cb`}<8B",
    "_c!(Tn>X%n>F>8}+&_6o#MX`b_5S{pjr-U1_uDq^-_+l4-?)G04nLdWBmeuq{Xf+0zx_Yd?Z5p$)a}3hKh*8N{Xf+0zx_Yd?Z5p$",
    ")a}3hKh*8N{XdlL|JeQ?>h|CM59;>c{txQ*-~JEk_TT;w>h|CM59;>c{txQ*-~JEk_TT;w>h|CM56bp`V*dwq`)~gTb^CAs2X*^z",
    "{|9yZZ~q5%`)~gTRlO(mK0~wk!&I(|KT751@yDs$BK{<kYew;>soXf;o61e%&r-Q2{ydeN#`{vaHf~DgX7LxPTo-?t%FW}iQn^L^",
    "btX3*#owfI<M`WDZW4c&$~E!#soXT)pUSoI52@TN{xOy7;sdGNJpL(_Tf{$S-v6r|o#gf3{uk>0{%`*ab^CAs3w8T%{|jaN-`M{`",
    "-TvGELf!t`|3cmV+y6q{{@edT-TvGELf!t`|3TgU+y6n`{@edS-TvGELD~LK?f;-||Ly;vZvXB7pl<)||DbOF?f;-||Ly;vZvXB7",
    "pl<)||DbOF?f;-||Ly;vZ2w#PKd9<oGVe3ej^pN3ZW8~R$~EzCsoXUFJ(X+YKT^3_{AViH#eb!8^Z4&nZV~^J$<0Rbzp30fZb{`P",
    "@qejY6Ngi|X~Zy-Yh#eg&0?6!b+MAl&0{r{Tg0YJt{cVXRBjwwQn^WNP34+6C6$}TwqfG^f4cT0umASHQ1|zL`(LQrfBRpk>hPUg",
    "`G0;r@KMfBKmY&$000000000000000000000000000000000000000000000000000000000000000000000000000fZE3Gbeq2g",
    "sM`Nl|DkOEXZjCi``_t5l<ogq|DkOE7y1uX`#&4$Ka}nNSpT7H|0ntnW&7XgKa}mi{U6lrzx^N7?Z5pW)a}3hAJpx?{U6lrzx^MS",
    "?SE(g2X*^z{|9yZZ~q5%`)~gTb^CAs2X*^z{|8lVA4c3e?m4(-_tksW4(wgqy|#DX{yl5gUa|YywSDVr`wv`m`P#Uf#g0_2i@T(9",
    "^SEm&w}_pY+<X+LrgG!>gj8-4pP0%u@ky!NG(I_%YvWT=xmnyTmFwbDQ@MG3S}M1QPtW8Qqquu2H;&U%xk;R!$~AG1RBjrdk;=7k",
    "&s1&}yHdF>J~Ne@$7iK-i}>t5ch-l=O-7@Wy#Cw&Lfzm0?SG+e|LuRFZvX9np=|%>_P<cK|MtI7xBvFPP`Cf~zfiaT_P<cK|MtI7",
    "xBvEkP`Cf~e^9so_J2^f|Mq`Sw*L$JKd9S(`#-4LfBQeE+kg8%sM~-0Kd9S(`#-4LfBQeE+kg8%sM~-0Kd9S(`#-2^GP3`Jsy-+2",
    "J|mOSI6gO(o5a0Rxh6g@m7B)BQ@J)iKb4!s7o>7sd|@g#k1tB)7O|GejYn~xRBjw+q;iuOrE*P-Q@LqOQn@yoRBjg2RIZCQm7B*b",
    "m0LuY$xTKvPvyq3NaZH+#i?8q_f6%dac1WIe<tloUjOZXq3-Yh_P<cK|MtI7xBvFPP`Cf~zfiaT_P<cK|MtI7xBvFPP`Cf~zfiXS",
    "WBXsI+kg8%sM~-0Kd9S(`#-4LfBQeE+kg8%sM~-0Kd9S(`#-4LfBQeE+kg8%DBJ&u{U6lrzx^N7?Z5pW)a}3hAJpx?{U6lrzx^Ln",
    "b-&d6jLhQxsazKiNaf~nRw}oM2WE23D9%ph#&J$6H;Hpoxh5Wz%1z_JsazWmN#$no&{VFAhoy4!cz7zei1RYJ=_nqN%8lcZsoW$U",
    "mC7}7ekwPON2hXaJSLT!#bZ;sE-pyr=JB{xZV`{qy#G%-I?3z5{V&x0{ono<>h|CM7wY!k{uj#jzp?*?y8XBRg}VK>|Ao5!xBrE@",
    "{kQ*xy8XBRg}VK>|AV^yxBr8>{kQ*vy8XBRgR=df+W$e_{@edS-TvGELEZk_|3TgU+y6n`{@edS-TvGELEZk_|3TgU+y6n`{@edS",
    "+5Wfoe^AvEGVe3ej^l}`+$5fq$~E!iRBjp<rgCjOC6$}SQ&YJvE=uL*ad9fQh^J+8vr#-fl^e(IRBjTNq;gGMn#xV%vQ(~(J*nI*",
    "_NH=OT%O9!<BC*n5&JT^ZWLFha^tuvm7B!=RIZ7uQ@LqelX?H2u06@?zx^-N{r%tm7wY!k{uk=@-~Jcs_TT;&>h|CM7wY!k{uk=@",
    "-~Jcs_TT;&%JzR|{|j~dZ~q5%`)~gTb^CAs2X*^z{|9yZZ~q5%`)~gTb^CAs2X*^z{|9yZZ~q5n``_9BLEZk_|3TgU+y6n`{@edS",
    "-TvGELEZk_|3Os;QtvY|i)W;AT|6_Do5!<KxkapJa`RDKo63#j*{R$lo|DQoaa}4mjf1IN8_!MUX7RjKu8Zqaxp^E)<reY$Ol~oX",
    "7o>9Icws6xi5I1EO}sdjo5o90xi(&!%FW_ssazK~q;m6kc`CPvS0vv5rx}e-^7?Q83w3}0xBrE@{kQ*xy8XBRg|hvh+y6q{{@edT",
    "-TvGELf!t`|3cmV+y6q{{@edT-TvGELEZk_|3TgU+y6n`{@edS+5Ru=|DbOF?f;-||Ly;vZvXB7pl<)||DbOF?f;-||Ly;vZvXB7",
    "pl<)||DbOF?f;;vW@P^d00000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000000000000000000000000000000000000000000000000000000000000000002M$FZ&bb!x=B`Va3L",
    "L>$}{F*yGD;l|Z}^0l|T_sSzz#Nopid|+^E?&#yAZu`3J8xKzJKb+lPO@Ez!+C>+icj)|AzTvbp4(z<}&^^xhi2Pv=pYV@&%wV{(",
    "x@q&4t*30;zT+-;-8tz0A9rj#b>z>n?dFwOJud!^{`qrOkA8f6|M=W35!d&B7dIUF{MHlw_fNguqh0+!gFE>@ee>pzuWzHfZC9m_",
    "MZ^9Zbfv#mH@;Cf->w1gf6s8Gf4;v~S8nV0@z3A%#zFsZ*k3ERe)?d4EuTLaZygN#&aCv;>XzGnL~J^)k2^0O^gSB(*UHutJ%8x3",
    "VgG%#(qF6FPxSnmcOUcx9`@Htf8A^Fq0hhjRl}YAbN#j2UvIm^*WdU$-vIys0000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "00000000000000000000000000000000000000000000000000000000000000000000000001RM~9QPocPOMbQt)U<tHEj00000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000Fd=Ttuw4J",
)
# Two ext4 images the reference mke2fs made (e2fsprogs 1.47.4, as
# tests/ext4_fixture.sh runs it; base85 of zlib) of one tree, at the stock Laser
# image's features: EXT4_REFERENCE with 1 KiB blocks, and EXT4_STOCK_BLOCK_REFERENCE
# with the stock image's 4 KiB blocks, in a last group the blocks do not fill. The
# tree holds a symlink of each kind, in its inode and in a block, a hard link, a
# FIFO, a file with a hole and one that is a hole throughout, a set-uid file with a
# capability, a file whose attributes lie in a block of their own, directories that
# outgrow one block, and every other block of a group free, for fragments.
EXT4_REFERENCE = zlib.decompress(base64.b85decode("".join(EXT4_PACKED)))
EXT4_SHA256 = "96171ad20b0f2cb151713f48474a5b0c44855d7b32c18fd07e8f717001d0a74b"
EXT4_SIZE = 4194304
EXT4_STOCK_BLOCK_PACKED = (
    "c-rjU2b@*)wKm{0L+>DnARQ4z+MGFa=FAbK3W6dkpeR-l5D)<=0*VC-_7Z!q*bDaFup^2UMHCe)_J)d;Zv#5pB<9P#$-TMBe?L#M",
    "oi&`7z+!;R>rWS{6p&a|Q>jbpq*6~tV@Z`%YG$SNUtIX>Q$7@=QYZiX=J>TwDz#?Kkk1R&eo<=u`|B0_`nJZe?=+3x^p2iP^fYa<",
    "$DZ5H-v0RWnsk{|XZY-9UH(^=>HbIS#R>{5RIF6FO4VxBYt*b&yG}v$eXRNGOKbP2{&j^^#oxt0i(cQL;`+BYM$h2Nsni7(QmIkV",
    "Ya3Mkqi?_GpS{;I`cJ{%_@4Hy8P-pu=PLQ71OV`#VC`qDy?*^XeXYuW_8D;VXM0AU`}c~T-qG{Wx=-tW|9Yq6*S=d2J%#JOcxLp(",
    "ug^@4UEVYLoVi!@^sf9{Mflw(iUmLSU;7DqLG%<x&+!F+_4>v=t4CiydU{u1_c{1qy#D4+Yd?W6h@Qfl>poA9Ua#`I*SA^Rvv&0L",
    "qo;TD4En3D|NX^&1^@s6kOYNMuP=<cd12JA3v2uF0001h5LJl!e}$<3SBUz51^piY004qiG3x&nqyAqp>i-q>e*gdg2vVh}|5u9o",
    "f2FAZSJM9h001CJm81S&IqLtFqyAr6{|5j7fFM<g`hS(E|5u6ne--^70001jR5j}VRipl2HR}IW^?v{W00>gGsQ*`s`hT^k|5wxh",
    "0RR9XNY$hMUp?yo)uaAjUH=CF0DvIXi28qxsQ=f9`hN}m9{>OVf>bl=|23ojUo-0eHT8c0000P5t*HOkiu!-8sQ=f}{{a91AV{^N",
    "{$D%l|Fxt3Ut9kN004j>)rtClov8oUiTZyX{T~1T0D@FE>i>14{$Drh|8@0$00008QoX4E*Nggpy{P}!)Bgbg03b*kME!q*sQ+&e",
    "_5Tg@e*gdg2vYs1|JRTDfBmTc*Vq36001CJ4Wj<vAnN}OqW<4N{|5j7fFNxc_5Tf{{=Z?=|2NeC0RR9XNDZU@-!SU`4Ws_wQ2z%2",
    "0DvHE6!rg&qW-^8)c-fq{{a91AV`g({@*C-|Ba&l-$?%l004j>HIDj!<EZ~Pj{1LN{T~1T0D`n})c-e*`v1mJ|KC{u2LJ$oAT^2l",
    "f0L;HH;MXx6a60m004s2H0u9NqyFDC>i<pke*gdg2vW1C|2K>Jf3v9nH`D(C001CJ&7=O`JnH|=qyFDq{|5j7fFQMq`hSb4|F?+x",
    "e+&H|0001j)H3S-Eu;S5GV1>=^?v{W00>g6sQ<T$`hTma|F_cr0RR9XNUfv(-#Y65t)u?mTK@+C0DvHE67~O0qW-^0)c-fp{{a91",
    "AV_VZ{@*6*|81iF-$wrj004j>Z5s9eO{4z5Y1IEW)&Bti03b+hqyFDE>i=z{{@+&r2LJ$oAhnD7f4ivvw~P9JJN+L3004rtS=9eG",
    "i~9d&QUBje{|5j7fFQMx`hWYV|F@6&e|!BO0001jw0YG3H;?-N=28FOT>l3E0DvHMi28qrsQ-6}`hN%g9{>OVg48kU{~e?L-!ba{",
    "9rb?z000P5r>OsTiu!-2sQ-7;{{a91AV{5~{@*$3|DB`$-&y|$004j>b&2|am#F`DiTZyR{T~1T0D@E$_5Y%%{})C5zexWF004j>",
    "rKA3zj{1K(>i=o|9{>OVf>a#!|Kh0s7f1cSSpNqA0DvH6qW+(W`hO<s{~7%s0001jR1)?7lBoZeME$=+{|5j7fFNa~{-2Hde>Up>",
    "S^XaX004qi8ukCusQ;Hn{l8TI2LJ$oAmyU|pNsl`F6#d|{T~1T0D@E&_5ZS{|CdGmzfAuJ004j><)i+ekNST;>i>ED9{>OVg0w}{",
    "|F?+x{}xgI-$MTf004j>b&dLe*Qoz@jrxCA{T~1T0D{yl>i^xM{@*R?|K0R|00008(w0&G-!kg|TSonVOZ^`J004s2J?j76qyFDL",
    ">i^yKe*gdg2vU!z|M!Uce~+mD_t5_V001CJYXATM00000fd6>E{c`{(|NQ3o-=6==e;(mq{q29+EBZ^_Kia=as_MG8>;GE)>w;9p",
    "-+jG;=o$P!@a?z!Ki)s-AAkGXKgs(aJ}3IiLp}ds|AN$A)&9Bv?O}iMe!;)t?|<v|PyO-!>%Viq{r+F!&wl^^EP8o^itFFr7(Ih4",
    "r&1SGNTo(auWeA(@Be=N|7Yy~P_K1A{r_P9!e4)G{_*EOYv&;WeEu^p`t@IOdBGq4`d|A0*}qBj?D8+!zwo0fmHV%o8vObtQ%6r2",
    "H*xyR|Ms^veTzvW$B*7;+Fnz(m@;Y7v@uh+m|FC=KmV=pcR&A~`Y+qR=enu!Ke+$z_MSRx>a@}O?=@!JgwfIR|KHF53;*u^(*pVV",
    "U*!*f|10>r`%e#K|BC<M{s$&}{}~D2e`dn>pOx_a4@&s{2Pb_0*$LnOkc97lXu|hDEaCefp78zWBz*rP62AYD3E%&ygztZJ!uOw>",
    "@coZT`2NQxeE;JTzW?zF-~WV!?|)*#_dhA&`=6Zf{ZC2w{--8<|34*s|I-q_|LF<e|BQt1e`dn>KP%z;pPlgi&q?_H=O%pr^Af)Q",
    "`3c|uf`spXVZ!&nDB=5GobdfGN%;PkCVc<P62AZC3EzKS!uP)-;rm~i@cpk!`2JTXeE(|_zW=oe-~YOV?|*&5_rD?G``?)G{pTlq",
    "|C<uN|IG>C|CWUBe`~_`zb)bW-=6UO?@0LmcP4!QyAr<t-3j0So`mmzZ^HM#FX8*&pYZ)3NcjE_CVc;g62AX}gzx`w!uNk9;rl<D",
    "@ckc4`2LS4eE%mBzW<X6-+y7k_kSwk`!7oP{!b@-|7Q}u|Kf!2|7^nde=gzsKcDdZUr6}=FD88dmlD4Jl7#R7a>Dn2CE@!oP5Az=",
    "CVc;83E%&<gzx`)!uMaE@crLN`2KGueE+u+zW<7Z@Benf_kSnh`@fs;{ohOY{_iJz{|^$r|H_2#|6#)S|0v=6f1L3BKS}uhp9Zpj",
    ">Tm3y`m_C0f42Ysl>h7f|CvAk`m+!|{`LOe$NzuVzr)Y}N~wSB<Nx`;WdHx&KmUE*um7HZ{PC~*XZsia)&5^ZPlaFSFaJY7{%bB>",
    "zv18e`9E#k#95uE&72n6&;Pai*Z(i<KWf~RE~7?|p4?^J#Hr&(js73|q4>A>|G&Ebm7o8A{p<g$|HilT^*{CNzyG?a!9V!x{||m2",
    "m@;Y7v@uho-vZWt{I~uGKmS=3z{h{(aew>Q|KHpHn}5;o|JDEE<G;^{$s<ONn=o$LfAbHZFIfA3YJc&k_Wm=U|9l(Dum6hw*vJ37",
    "gzvvP;roA|@cn;C`2Ig8eE**kzW>h&-~X3{@4qJD`~Oe;Eu#PA{R<Mle__J+uaNNlD<*vZN(tY;a>DnolJNbjCVc;D3E#hZ!uPL{",
    "@cnBheE(Vr-@kUk_pg)i{p%)t|9T1Ee}jbYUq9jdH%R#Y8zy}Jh6&$)qlE9@DB=4zPWb*CCw%`V3E#hI!uM~M@co-7eE${+-@j$T",
    "_ivT({aYt||4kCUf18BwziGnvZ=3M_+a-Me%@V$U`-JbmdBXSaknsIGCVc-+3E#hS!uRiz@coMtzJEI5`xhsC|4hR7FG=|R*@W+3",
    "n(+N|3E#gg;rr(kzW){p-@j|Z_wSbQ{kKf`{@oM4e~*Ok-!tL+_e%Kwy%WBFpM>wfRl@i0oACYnC4B#_6TW}{gzrBf;rnls@cp+<",
    "`2GVEzW;U!-+xfT_uoF@`|ptO{dY|G{(}>~|B!_5KQ!U{@09TUcTV{J!xFy#E(za%*M#psJmLHAmhk;|Px$_OBz*rp6Tbgm3EzM3",
    "gzrBh;rowF`2PDOeE(4a>|Yo?HB$wJoy+IK!p_k<HBxK;yuIp$6DCca)?v(~=@Un-eQoU@l~<);<hXs;{rQ)**5xY{jv6;5b?my=",
    "Diw_0fAYFNmhZTA?^i8c_kI*OeqFX=r7`2iOgdrxTrhUTlu;+H`*x}ojGZ)L^r+4w$4!jhKWY8zRVIv^xZla^U#~J@(!_l`ul<7P",
    "{ZrO|-wLLTm^f<E{_DTeslVo?PM9>~x7?rBe;*2_P9L}KfBLlb-^aqKGsaDw8qFvC`ucBww&~i>XQOYoaK^Y%qmPY#Fjm&CR&dbh",
    "DU+uD`uzd`0D%8gHU6Uiud1`Y{{sL30D-CNhX4Qo0Q7$V002P$2LJ#7{@tzp_x>xS)}292Rf?X<(NiV0{_<h9=&7Fi?M^^y-Oaz+",
    "(Nib2{%;%9i=GXlr+#Yf{k>Fb!{})kJsU+&qv&ZIJsU?)ljvz0J<X!0dGxeMt-pQPDtcN+&nD5+CVDoFp0?4`E_ybLp7znRdGvIM",
    "o{rJeDSFnPC+HGAMbVRvp5o}qL{CZdWTU4vdUDZI7Crgs*&=$nMo+is*)n>%M^6tQb^rhX5@g!g(Jc>{K5n1=T8^ADX~x8sV<ydP",
    "Iez;7lc%<vbl~VIE!Vz0VZ=eRT8^5uZ*^H&Sy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?G",
    "Sy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?G",
    "Sy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?G",
    "Sy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?G",
    "Sy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?G",
    "Sy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?GSy@?G*>JKc004mhK((T$W~!jDbM&@w-CS7MIeMq|y18QEsL`V**Ihps",
    "j43Kg*Nf-k4dOXdKb}h(#B+ATcrI-i&$*4_xvWt<=Np&L>7tF}Io%|li<`!Crdd3fG>_+Oi+C<=8PB;^@m$tAp7WcO&&5S;;yJx(",
    "JQuf(=S;hJF4-)ev+d)#bn|%5b%^J(j`5uDR6b{lI>&RmOFS1B#d9Vd&n3n2oXx~@X-PcivhiG28qfJ$`CL*|7SHK?JQr^f&zY|A",
    "T+%I`vs=b<Y4>=}^@!)Pp7EUTRX%5nddG9RPdpcI70;Qz@m$g`p0iuWb7}v0&JBp?vTfoyzis(kS~M`8)7!;!@t}ClY#+}hJH&H#",
    "$9OIs9M8ES@mw}Ep7T4E&$*(V<2gMno{M*h=ghA0TrxbKv%AG}>F)8I+asRK_KfHJUgdLH(cbZ#9ud#QBjY)<Pdt~5is$U;crG0i",
    "&$)f$xom7a=f{=L`J(ahoZc^<izmc$X8(9DnHbO6N%34dIi7O|#B<q{c+OA#ZB7>zO^fIB^mr~lFrG6r;<;pIJZERcbLm0xoI5z4",
    "%Vx)O{*dxHU36$Xrw@zg;=|)PGbf%)j)>>%k?~x5R6OU7j_0zu@ti*<n)_E@JFolg0RRC0OKShF|JV9m|F09xE9+D*7&me1xKX1!",
    "Pn$W-j}-s_0Q{#~-|zh+%>V!Z5VE48wDJ!C006=F|6=_g0001j@BbP79{>OVg75z&`ab{w00iIvv-&>(000Ev|4a3M00008zW?X+",
    "e*gdg2)_T9>Hh!#01$lt&+GpH000nr|4$d`{{R305Pbhn>;C`%01$ltFV_D7001EP{-4qR0RR9X`2Js_{{sL3K=A!PtN#N406_5l",
    "zf}JR004mC`+rXV2LJ$o;QN1>{to~E0KxbFy#5aW005!)|KcM39{>OVg75!n{T~1T0D|xT#ri)0000Ev|1<hO00004-~UVWe*gdg",
    "2)_Sk^?v{W00_SSm+Joj000nt|Ig|F0000GeE%=g{{a91Ao%{D*Z%<k03h`KpDEJ+0RR9X`2L^P{{a91Ao%`Ytp5W506_5lKcoKx",
    "002Pn{l7&22LJ$o;QN18{|5j7fZ+Ross0ZD006=F|D6600002N_y02e9{>OVg75!%{T~1T07CEoB}Mu_00004-~ZG4KL7v#1mFLQ",
    "^?v{W00_SSXY_vn000QS|Ci|h0000GeE-kt{{R305PbhH)&Bti03i7OpVR*V001EP{$Hm50{{R(@clop{{sL3K<NEHTcrO3002Pn",
    "{Xeb$0{{R(@cqA7{|5j7fZ+RoM*jx@0D$28e~JDN0002N_y4T^4*&oF!T0}C{T~1T0D|xTIsG31004sT|7H3=00004-~aRaKL7v#",
    "gx>#4i}Zg0000QS|EKkT00008zW*2N{{R305Pbj7=>Gr!01$ltFVX)2001EP{-4$V0RR9X`2Jt2{{sL3K=A!Pr~d;006_5lzfAuJ",
    "004mC`+r{l2LJ$o(EER`NdE@_0D$28e_H<s004mC`+u?i4*&oF!T0}+{to~E0KxbF68#?l004sT|5^PX0001j@BgLxKL7v#1mFL2",
    "`ab{w00iIv%k+N$000QS|L66800008z5kaL>Hh!#01$ltPwW2x000nt|1Z}60RR9X`2L^K{{a91Ao%`YqW=Q`06_5lKdb)(002Pn",
    "{l8TI2LJ$o;QN10{|5j7fZ+Ronf?y|006=F|GfSW0001?_y2s6{to~E0KxbFwEhnO006=F|6=_g0001j@BbP79{>OVg75z&`ab{w",
    "00iIvv-&>(000Ev|4a3M00008zW?X+e*gdg2)_T9>Hh!#01$lt&+GpH000oUbWxH14*&oF!T0~P{to~E0KxbFV*MWg004sT{~7%s",
    "0001j@BbzGKL7v#1mFL&`ab{w00iIvOZ9&M000QS|L63700008zW<l${{R305Pbj7>;C`%01$frPZ#O`0000GeE(1D{{R305PbhH",
    "*8c$j03i7OpV9vT001EP{$Ha10{{R(@clol{{sL3K=A#)RR0G60D$28e@_1g004mC`+u4K4*&oF!T0~X{to~E0HOE);v)SY00002",
    "cU<(;OcfM%j@}kV&#F3wg`GS5aRC4TfRIcZH*uDK000000KzsC00008-YftB03diB+YWl{zGv?m()8nfRy_9DXZdU18rSglr@B>M",
    ")a=twt5sa_>P?Rxw8PHb-q`Dd8PhI1vE~IA9x}ID{jsO**=WIlL(Vv{!X>xeb#(t}T}EB<bJycnzCP>t8FznkYn6i+PyG6W-P(TL",
    "`n|b3ANKRmxrd)H|L*QX_qgG_Cy#z`c)HDZE9T4|JN)$@7p|V)vCY!X*Y5jdgB_b){9T1yS-qF<uC=si$e^O;W4C|o*7pw_x6wA2",
    "fAZBucfB!f|BI)0D*R}#4<8;hc;ly=K6^v=>C;v{v`3u|4_1Hpjq7&Xbk_=V_nUs&6Z=$Z`@y0!YP6m><NJzL=b!M|=q-OdVYBo5",
    "9sTOy_gBq4yZNI_j%az^s_}Dr-I!bO&BOf`4yknNeovp-d4s{luUxd~?1#>&bzA$PxgI|qy~FV*|7msis)uY*aqRO4K6q#4HG7=j",
    "cJ}!@4r%zpHC@}yTYcdC$D8hQ?p|L_-hO7|nz@Vix;@pY-SYACud7h$pn8u@JD}sCgLa$p#k3|*9zA^G%39kT@y3i1wM)O*?}ei-",
    "Z+QRdkDWU3!-FP1RH0eFR-O8+-13Rl@7$kVKCIsU-ETa;cDu*7n{)Rz+ozhhy{}ijOuFBDL#9-{<;y|0EP1T@;M&<4LyKPhc<V0r",
    ")Ee{3h1DnQH}KY<&%N@~ZI>K&<1aIwykc3u``b6F*R#&Mr_H#3uT`Z>n$MV9z1cmJhV?mphn?T<F#7Y}n+=#XaJP~B&6{*s?|teH",
    "{q}^eC*1eVx83%ed}*ha*PZsr^ScghJE!>AWe=Qm=8;FQeD=$mUOVBe#@#kM`lihvc<r$7+s$j-^~i2F-Z-UAhuK%1yI}5&YyLFz",
    "<ad4?wC8JE&Ya(6+qT^gm{t3TGhga_{n4L(v)vtMzE!cX$M~)n?Y8NWT{h~s=&B=LzJA-TyFdQgjF(1r*f2F}?48FQe%Hi1{&ewX",
    "ogTRE+p`;WzwD7`J3X=4OP!C|XV~gHZ>-sP!y}emQum-4eIMyu^R0q=7B{K)_9m}ZX_K$`%}z76e(J-kN7Vo1nNM!(x9ww3EWB-b",
    "&v%E9FP=B%<hKXS?tRq#uOGN<!-7Q@4?3sEiXUdTd~DS@S3Y~wo%iqDeV2`|{AIiM+kSWFtyQkr`@Q;ehGbu9P`FRMIp;k)_{Iqj",
    ")_t?`*;B3?QoTWkL3L`i+~}p3=A7T>k<VWIY(THs+upzAiQ2o*Po+k8I=K4$IX~~%_KZ(QesXu8IrFxwKliYyJGE@M>EaW|pMTza",
    "$F7?E%z57pPEY&hfj-x?+3@!B%C>uN!Y<#A>GD?X9?x9Za<AUQ_IdiW77dra(`o4JSNpu$==C8RewrQp;8X7n`1<IMS6x?m$DIxt",
    "(BPK-$NhN9$a_yL-SV-!N*ZQQDVo~wwQpxN*zJwYGVRaUs=+>IJl*byy^i_t<~cns|M1{jYVH2b;q|ZYao@%_e*fX%8q;$fewugf",
    "Hg&GZ)Hw3G_m@qY|JIWCmu1hJyrkk~2TZ$bV9Sl#S9-qY9XoVtGIe~Vk=>f~e6jDrV^9CG?fzXW=AXKE>BQ=<eQ^G;y6qmDxJ$p%",
    "-L9^eI&;O8Bl92jx?{^B%XWMD$YW=;JG|jf$L?^$Mqlmm_2ZY^bnV{rKFKb8>CP#q?A3PElIyl=ctMT#SMSq(y8~u!()!3XQ{TN~",
    "+;$_rSbTZ<h%4Xdk!rF0+RX>`IeFLm3+81vsXF(y<FY3`w#P|T*4$F>jeCyjxaOxXzPUL+<?i}pTaLeFi)k~?TX{~y3F#(Z&e-|x",
    "i97yuVUxE$c=M$P&)Bp3@<&F#m-?jUFAo*n`}Iwi=KJ6DO4kdfv?_h*g?@czZ~NjG_oh3v9C**XxAty%S(Q!B+<(*yFa5M{@zbT_",
    "A3f-pCkxK&Ftlf#+b0ZbbKb08eVYsz(z(?JJv&@q``sPJZ+FJt3k$w|e{%oVt{S&&&xIQ;I4ym3uZj=td(w6dOJ=p*YVhHQ+<Ex{",
    "RhJ)i{5JVL7A#ru!-ye$K3UQ7vfJ*sw&ot$35y0@dC9yATb#1`glyZ=E~_f+Gw!1&Ru2FA^nK>u{^r!HUs^rzn0H>>{qwptUpeHE",
    "=Pw_)?SzX*ZT-bfEjPM!%G|4K&S_fzg=+mzt-JlOQOggV{niI(j@w|5N>{wszkR{pr@j5-RrlO*$XADTz2}MtFMjQZYac#$-o`7_",
    "kLUMT()-fhXP@`OduLT$Q|Z(FMhsfD=<s2$Y<|!|;}6&(wdLb4<r{2v(hlu9*86&Sl_|q6+Wz3eZ`v&RvCb72+<auC83$cF;k`RH",
    "Zc=%{lpPMO{KSTjFTG;^SF^u<{HPax{;c2N>-Ky#d)WgQcKg$7^)Br_<Br|8IcRme`YW5f|5bwln;x>mkFVU@ebvxCm(I)7*mlB~",
    "Gt>7>t9)D8@l8IwbJ(Z1zrAp5<Ckl7Skn9B)}PhA<EuKO-Wu4Z;()6P9^T}Y&-c8qQt9j^dk*Z?s8634T7BN>s1Hk?>2+??Hygcu",
    "$!FVE=(yD>pU$4ranl!T9iFN;Xz+vE^cZ-|C;N8zuIY@_Wy20x)~wRXFCOf2?%eawT{UCddv;phd-G$)4{H0}!qfL1HsQrN$4<HQ",
    "$=5D^<(&f#nRD=ue|r7lCptWS?y2*BZoY5JF)KgZeBgCIUVP}JE=Qd_c8f(jOuw^vr};k)9)8)i3;NIf=*Lqh%<O#3E}x#-ZgAZn",
    "YE^&i>Y2yXSlMXWafL%~d+x(IYic~v{<Xue`0CI;Q$D<8+T&N=)c@s)H&1VM^K(bezH?%aMelu_S~_^emRH_AuTR6#Rdzo8@D;ny",
    "?sr+s;?`%6J#>eI?=5`b?63QOnR@lSMfcC|yX$*fH9daxSx0YN<$<a-p7`X5cDue)x90F$mTrCOPv>shd*h2=Uj2CUpML!OjiY)u",
    "y>^f9W-YEY>Ft4c6&_mU%q#j$Tb_RWyGn=m{dl|6o6lZx%!0CoW9MEoxaA&qT>Jf#FC1HI%+RrCoK;e_+VDOv-P_@T%@)-<vg7Wn",
    "+7B7|NWJ<GFU&MOYte`^C$wl)_(-Ks4jDH2nfCL}Xt7b@wAWu*@zjHhx-IOoZ`bCV7j`^i^yI;}EZFw&)WPHW-dTUvR=IW$*1PMH",
    ";!#bz9o^*hl`q{o;jss2);MPA_lHc|Y{wgSe>Xkyf?CHPRJFt7Ti^B5rSF}#`1@0L?f%3qXaDkEx7F{@7}Tup<HNpg&|%?iokx5&",
    "aoHEcZ`pE-M>cx&wGB6)wE11nzH;`XA8mEv=2a>m-Eha5FZX!t$d3=Y`^DDPUVftRz^z}s`})39X0Pu4!%q9W*7MMA6ZiY+sAKxw",
    "UVF<cKA86Q;5{z8uw>{<%j<16YkIT$7dAZemt{l0Y1g(=>)!3}JA7e<d!Ksg)hqfOdFz%>*X?}rs7CMHdRE&#TitO|gBmxVa$|!^",
    "eXjjt%`?mU@Avwu=U)5a?m9QO9$Np}miG+1{G)FweSgutlLlPfXS+5(*8e_JWytbFUpfBNhVLJHz=bu(AF<o_v-_^-zhqg}G2K^v",
    "ckQQdHn{Dr)qS_`-}ba_SD$hAf@-rrIAzP5>i@91N1b`c-9F^)Wfcc>Y`F0=6Yu`?#5y%^sy$@yuO1z`=!4DQJ~(xK_uB{7e7A19",
    "_itV}?BXk07j63WnftB&V(SJ=@2Fq>t0O;qA^*&`1t0$Mz)dY)E$Y^0*h$;WYuzHX+pI-zoPO7L4^8~)`Y|^>v48Qw=T2QVyU~~9",
    "kNIdp=}QMc|8cFOK0BmO_q`g=J!#JSCpMV+%*dy=>NWi3S-Z8F-Fc@8ofpiie^9*(TRr>qYbP9h+cg_5f48h{(Jfc)cFCR{tL)Z&",
    "&SB@R{Nec#0|y;4`lJaj9KUOmDcSpXJo|?U1MZk{UiT>j#tuC6!39&A-O!?8$<C7>oOan2pUquech_16PXFSYdWYUSrfro6Ypf|~",
    "KmSj4Zu#<(Cr|qPse3Lv{D}*OE~)Ts;c=DcuUxXM=LgNUIQ!ge?Yf2U>~YWmFZ_I6uN@y6(dqh!tL<Ooy1EsYUt0I8>!0hpWYMG3",
    "Pi_1}s@aKKec9u!;_sT=^3Yj3>@%nDNf%u*@!{b!Mt$A3_=ERGy?^OD3l=qaqg9{JzPst0dNmh4)Nb;2KTQ}u==~!;-gx=W2Q+Rt",
    "af8BK=Utu~lkGF-#37?sv~Rue+^+4e?z7Y2W_RYNwVv2$vkMwzTUD6y%_ToBZCLM-+`w}N_w9F8;U+`Ad}o8BmsMKXqvfr2mo9l|",
    ")zIdZR&+Z3{=rjjeXrt|{qA~h#>ioBwyo6Ui}!k^7R-C1#e<LZtvjM}gI$hj_r~=fKY3dFBbrV=_{p|2+w}SA@*7S%_wr1Wx1L!r",
    "aI3{jue^NZft_wx^5Ke6w@z+6<?a5byz=rkLq1&EblZKJ9(iY@?mu=vzWe!|z8X+@=;GE_pVeT^SDQZ2=Y`GQ?%1t+?<4yxe)x{!",
    "PQzb2{+os0zC3W+UiIEQ|NSwSEZF&j3vb@(hCQyX`QFNl7goK#+T_EJs(s$<tCoB^?)-Z`Jodm3w*L5`y@$6P-TCvP8SNgquxsYT",
    "_aD7{n{$8MufgYS##~o6@R12Oe)jHH_q42Y`3;9&zIBC_t7lJs?e&wNJMmBVJhj)eb5plfTRG>T&f9L$>a3YhPW$N9LFW#dwnN!9",
    "N7lM%kC&HDyLjITXK#A#z2}b4A3eVJ_?Pnozq#z@kH;?C_~bi3zI;)ebMD^a#tk>Ecix%`cYS>B>Mze(eP84LyWa3!LG|7@E&O1o",
    "(T`>Jezn&-r_K4|rRVFOG5xMNm%qJxn<_grY4z%>9apqE|Mi_0|4_L1{M|}#Zrt|uce)-haMb3bmQNXcPtT7x`RLTAcYpEyJu0;s",
    "v*CC9+|%UIn~uBrg;PJAaqSOVzd7`*fxXu3_|xZAI}f}jf7YI@$8NK@#p^%c`2F)w-hFY8Di@!!_|7L@T+{93&a=<xbjri44%z#~",
    "`zpP6^8?k|R=f71R}QIl;xVrty!rg277m;{?wDVCe3zRwWKiF|UwYxB1BX|;^@LTM9+qC*`ih^XA9Bi=OBX%<;kNHz{&mN94=5U1",
    "@rAw5|6#ua_a1jmi?@2+dDyovoczXwt*dr_=jx+g*l*XzFSxziwXc4;=cobm#}$=sd}8H#4>!B^h&nG_c<^mMZTakpEtXcyZddJ`",
    "rMvHa%Yw(deAW8k=HD*3t<Uy5bsg};rIUX?>)A7(Upcn@(=DgJJ8;7@);x1wuHJ-WPX6i0FAqKBlfFl^sJY_Vp9d_j`|7IUo9}kp",
    "&G!#q^KRSCI^Wc4>~-A_y#M^`uf1=^(r;>AJ+$N116G{1YEYd{6>nIz!`QBu4p=<0bK`#Vc4<4H(e^vMGjNB~-#qi_?RJ{gxka~C",
    "E516h$D|pL)OzK<O~>}V?TS}=T=vGcBP&cj>+4}3@Bj0QZD(KDYvPHGH+$i};aj(Fvbsa*?UN3?s{i>7hOS)kXl~joA6}9gIQ{0S",
    "nbSW#rTsPIUm3aQu1_xbtkOFJ_bb@ufiA_(mrY0?(PrLr%?di@)=a25@t9YawRyR?YK6hoKb~{X7uTJ;NrfBVZ?NOr*NnKl@~!h)",
    "9k=~i+dQyS=UH1%X}YAx9$RIGpD^mt6;HnP+*Pv=+V0Ie5BzG2H7(vMIQ;w1PX2bMIaMBiyY-|am)0KDe){>F9Ju#|i#8fjqhqy=",
    "b1%HK^F_1wtNU5~)weJHx!w)cPioMm#`U)xR@8LrIit=g+j~LJCQny={N9V^FDonDf6D21eLuZT;eh-1-u2s4PMLhtypx|jwzS^9",
    "?Qgj0+dUf&{^5vJ>CzLc-oE_w*JjVH{_;_8-r8`B14{;dI{UpHb}2mL$pQ2F>{=`R;a88Jy{2BJ<6r)IcJqTiI4a+5@%%M!-gkE9",
    "gj;@@dvUiO_a8O;jXn=e9K2xPhd*z)`{b<_zuETA-S>zZP~*#+{W7l8{QJ%xvEsxBHte^2Q2wS#=l5(e_5D=^`L{YZ>~~1*WxE_v",
    "r%~?a;woqE*XPE8d+jv$nNK@@^~RO2J~989vGwj-UGLUcw*BFVLA!n0cfq)(sm1r)`9ja?)%HF9lZ%Uccc^yeHp^e%s^xayH-Bbf",
    "!-JPSf9sjsY~ACTZcEQ=dGon%G}>XyR`Xi6KL3CN?;13B@0%t)d)5(+pL^!{pT5~-$Eo`~b?K;7@z<kwzoodtsT+>%wy?#rs>|9=",
    "`EkNsg^Ro9R`%O7l`8zGAeBlL{EdG<prGK<I&0r{i=Gi9*8X?xmmORFWg|zf{VxCj0PtTi@}Dr`pD=3NlrE!2kDlCR+{CHlMvd+~",
    "ZRWI2)5ea7{xV{}(NjC^KWWP7weL@i{xZ7L)NwPX&FVCA*0kuA=!?cpoHS~5r~RU@J=F&g0002~jZGart<&^zqx=y70000Gu+yTa",
    "W~!jDbM&@w-CS7MIeO>xb#ujnkwr!6GvYaOW;|!lis#(f@ti-Wd`_p&jpxjH@ti$Bo^uz(bN<5exj21MJZCPB=j<i%oVzrh^Ou#+",
    "ne^rHoS7HT*(>5XcV#^1uPUEQ(pSfG=9+lUUK`K3>*6_oefgYC-w@B48{;`UKb~_p#dH4V^0_p9OFU<8jpyub@tnIop7VE<&$;xS",
    "@tnCUp0jtybMBsa&fi-;m!<EE=gj@_oP8jka}UOI{-N?YpI#8pnTO*!`$#<J9*yVxW53PmqV(hOoOvRivroozZecv<pDLfz=|%CJ",
    "c{-l6&%|?XaXjarEuV|i&&6}*`FPI05YM?6<2nCQ`J72FiRaAA@tl1no^wm%Isa<;T#{ZE&zaZaIs1A%=a$EF{*CfEn|?E%GjGLn",
    "c11kr-j3(|JLPj}`rUZWycf^e_v1PDK|JSIme0BLhw+^GD4w$)$8+wJc+P)XK9{9Gi|5Se@tpl4o^xNubN;LHIiLPIo-?cBIr~jK",
    "=e~{S{CB_2#YO4W@tpZSp0hv1bMD7@&i_<Cr_(>jbLN+L&aR2)+}eLx>eo46P(Bx@3*$LcA)d1p<2hF;p7WK<=S;dvJZGxLbGBMM",
    "=c>nZzDD_6lCBxgnOgCjtsT#~I`N#ZTRvyg_2N0RK|E*c$8)YhJm)topG(sX<2kcYJZBrlbFOhb=Ql2&bLl4WoM{@**=F&aYaY+}",
    "7UgqUx@A0PTE%m=bv)-biRXNq@;RU0G@dhU<2l<do^zYUbH4p=bEYW0c|2!2#B;V|Jm)&abG~!=oKAO%=S)#NXVdYVD~{)UrhG0=",
    "m&9`>8_(I&c+TbGIbT*jNB=|doY^9tvt8pk*Dap&Tb9oy>F)8I=@HM_p7EUP70>zJ<#RUOC!RA~#dEfAJm>nwbAIdcxisBBo-+gD",
    "IlE0f=eCXK{J`=#m)<U(GlSweyL~+8c8KTvj^%S%dT=~vhQxDrXgue3is$^!<#RqgES@vF#B+Anc+L%v<})g<oAW;N1mOSD$O)77",
    "*{@|(@>@<C({k#JaZ{(Z+-L0Q(NjnJCjtNf03f*jpV9vT001EP{-4$V0RR9X`2L^M{{a91Ao%{D*Z%<k03h`KpLYKb0002O@Bi-q",
    "0RR9%`2FAgKL7v#2*3Zk{|5j70O9w4_x}I@03i7OU+n%L0001l-~ZkJ0{{Sk@cX~}e*gdg5Ptu6{|^8F0K)J8?*9P*06_5lKjZ!%",
    "0001l-~ZkJ0{{Sk@cX~}e*gdg5Ptu6{|^8F0K)J8?*9P*06_5lzr_7N00008zyG`c2LJ#7;rD;{{{R30ApHLC{vQAU0EFNF-Twms",
    "0D$28f7bm!00008zyG`c2LJ#7;rD;{{{R30ApHLC{vQAU0EFNF-Twms0D$28f2sR_0000Ge*bs>4*&oF!tej?{{a91K=}RN{XYNz",
    "00_VTyZ;9O006=F|D5}O0000Ge*bs>4*&oF!tej?{{a91K=}RN{XYNz00_VTyZ;9O006=F|1$Ug0000W{QmF$9{>OVgx~+&{{sL3",
    "fbjdj`+ooc01$rvcmEFn004sT|9SWS0000W{QmF$9{>OVgx~+&{{sL3fbjdj`+ooc01$rvcmEFn002Vo|LG$4{{R30ApHLC{vQAU",
    "0EFNF-Twms0D$oOzx#gx000nv|9Afn0001j@BeA{{{R30ApHLC{vQAU0EFNF-Twms0D$oOzx#gx000nv|9Afn0001j@BhW_{{a91",
    "K=}RN{XYNz00_VTyZ;9O0080lfA{|Y001ET{_p-D00004-~Ti2{{a91K=}RN{XYNz00_VTyZ;9O0080lfA{|Y001ET{_p-D00004",
    "-~UV8{{sL3fbjdj`+ooc01$rvcmEFn006@8|L*?*002Pv{onmR00008zW-<4{{sL3fbjdj`+ooc01$rvcmEFn006@8|L*?*002Pv",
    "{onmR00008zW<lH{|5j70O9w4_x}I@03iJS@BSYE004yF|K0xs004mS`@j2t0000GeE-k6{|5j70O9w4_x}I@03iJS@BSYE004yF",
    "|K0xs004mS`@j2t0000GeE%<V{|^8F0K)J8?*9P*06_Tt-~B%T000QT|GWPO0002t_kZ{Q0000W`2L@F{|^8F0K)J8?*9P*06_Tt",
    "-~B%T000QT|GWPO0002t_kZ{Q0000W^!{I5<o+K3004yF|K0xs004mS`@j2t0000Ge*bs>4*&oF!tej?{{a91K=A!P?fxGC004yF",
    "|K0xs004mS`@j2t0000Ge*bs>4*&oF!tej?{{a91K=A#)*!@2M000QT|GWPO0002t_kZ{Q0000W{QmF$9{>OVgx~+&{{sL3fZ+Ro",
    "#{EA4000QT|GWPO0002t_kZ{Q0000W{QmF$9{>OVgx~+&{{sL3fZ+RoiTi&5000nv|9Afn0002O@Bi-q0RR9%`2FAgKL7v#2*3Zk",
    "{|5j70KxbFtowfe000nv|9Afn0002O@Bi-q0RR9%`2FAgKL7v#2*3Zk{|5j70KxbFQuqG=001ET{_p-D0001l-~ZkJ0{{Sk@cX~}",
    "e*gdg5Ptu6{|^8F0D|xTIrskn001ET{_p-D0001l-~ZkJ0{{Sk@cX~}e*gdg5Ptu6{|^8F0D|xTW$yn0002Pv{onmR00008zyG`c",
    "2LJ#7;rD;{{{R30ApHLC{vQAU00iIv^X~rv002Pv{onmR00008zyG`c2LJ#7;rD;{{{R30ApHLC{vQAU0EFKEGez$I0RR9%`2FAg",
    "KL7v#2*3Zk{|5j70O9w4_x}I@03iJS@BSYE000Ev|I_aO0RR9%`2FAgKL7v#2*3Zk{|5j70O9w4_x}I@03iJS@BSYE000Ev|BK!K",
    "0{{Sk@cX~}e*gdg5Ptu6{|^8F0K)J8?*9P*06_Tt-~B%T000QS|7YC)0{{Sk@cX~}e*gdg5Ptu6{|^8F0K)J8?*9P*06_Tt-~B%T",
    "000QS|ChM`2LJ#7;rD;{{{R30ApHLC{vQAU0EFNF-Twms0D$oOzx#gx000nt|IfPr2LJ#7;rD;{{{R30ApHLC{vQAU0EFNF-Twms",
    "0D$oOzx#gx000nt|1Wj_4*&oF!tej?{{a91K=}RN{XYNz00_VTyZ;9O0080lfA{|Y001EP{-1OI4*&oF!tej?{{a91K=}RN{XYNz",
    "00_VTyZ;9O0080lfA{|Y001EP{$J+)9{>OVgx~+&{{sL3fbjdj`+ooc01$rvcmEFn006@8|L*?*002Pn{Xg&i9{>OVgx~+&{{sL3",
    "fbjdj`+ooc01$rvcmEFn006@8|L*?*002O^ii*;jJ^%m!1mFLQ^?v{W00_SSXY_vn000QS|Ci|h0000GeE-kt{{R305PbhH)&Bti",
    "03i7OpVR*V001EP{$Hm50{{R(@clop{{sL3K<NEHU8Mg5002Pn{Xeb$0{{R(@cqA7{|5j7fZ+RoM*jx@0D$28e~JDN0002N_y4T^",
    "4*&oF!T0}C{T~1T0D|xTIsG31004sT|7H3=00004-~aRaKL7v#gx>#)i}Zg0000QS|EKkT00008zW*2N{{R305Pbj7=>Gr!01$lt",
    "FVX)2001EP{-4$V0RR9X`2Jt2{{sL3K=A!Pr~d;006_5lzfAuJ004mC`+r{l2LJ$o(EER;NdE@_0D$28e_H<s004mC`+u?i4*&oF",
    "!T0}+{to~E0KxbF68#?l004sT|5^PX0001j@BgLxKL7v#1mFL2`ab{w00iIv%k+N$000QS|L66800008z5kaK>Hh!#01$ltPwW2x",
    "000nt|1Z}60RR9X`2L^K{{a91Ao%`YqW=Q`06_5lKdb)(002Pn{l8TI2LJ$o;QN10{|5j7fZ+Ronf?y|006=F|GfSW0001?_y25>",
    "{to~E0KxbFwEhnO006=F|6=_g0001j@BbP79{>OVg75z&`ab{w00iIvv-&>(000Ev|4a3M00008zW?X+e*gdg2)_T9>Hh!#01$lt",
    "&+GpH000nr|1T}l{{a91Ao%{D*8c$j03i7OU#$NF002Pn{Xe7s0{{R(@cq9;{|5j7fZ+RoR{sY80D#a{O{FfWlS(}qjU`o5shO45",
    "e{tcjPx(-gN}c@ko8#9$snnV^Lq0E9`$ehs@2^+z>)RT?zSA^%(>r=H(bKfa9(!&(d;8<hYtm&>o#C^ab@^Xeru!eQ7b_^NP_a_w",
    "DpjjhuTisB?K%a~_p#=$FRk69`qvdw6@M51EP8!|itFFr7(Ih4r&1SGNTo(auWeBEkG}n$fA(I>=syL2<9ph-W>`Oso~z`S5&!_e",
    "zq7TCwb!pbeXYuW)_|Ko+cWC^y`rag^gOh#*8l$XPRFl(w;*~7*M0HK=!svSnHsyiXVjT{MNjX_zx^$O-xbAzpZl*Z=mpVJ7(K@q",
    "{MG9l_pBa${pjgkeO(9ti`U=WX>EZoh@Qfl>w0?hdX?Y3zRlvEwWF^eJ-wr6&|iK1?=SW<000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000000000000000000000000000000000000000000000000000000000{vUhy0c>eq-f{fd1r-r{7ZvPS",
    "F23)3+Iy@q)x;zw_6EA@E-Wm&lm)5MK~b?QVpr_Fcg5a&uh=^_?22T8K?gPQi6mz7e?Fg?bIZ<i=gx2L&dz-Axw97l00000;J@#z",
    "qzn4-000000002M|DIEhjEJoxPCWCpJ<fZa`^^5T*yfzq=f2$bj8$i!{nn~2kF~2V_|G5g_<QgF?(_d;T#)_iitpd8`2O9C?_Xbh",
    "{~pEn?^%5RhT{A8D!zYX@%@{M@87%l{(Xw?-?#Yw{fh73Tzvoj#rGdjeE<E5??15k{)39|Ke+h*LyGS|wD|tRitoRF@%@Jv-+x5$",
    "{YMtxe^l}PM;G6JO!5847T<qd@%_ga-~WK(`yW_*{|UwSKdAWr2N&P}kmCDKEWZDt#rHp~`2L3%-~Wi>`yW|+|D%fUe{}Kvk14+Y",
    "vBmeFRDA#Aitj(U`2NQi-~WW-`=3~R|C5UEe{%8tPbt3tsm1p{t@!?@7vFzM@%_&zzW<rU_dl!n{%058|D59cpIdzY^NR0(e)0V;",
    "D8B!N#rMCc`2H6c-~W>0`(Ijo|I3Q+e|ho!uPDC%mBshJs`&m_7vKMy;`?7)eE;i;?|*&q{ck9~|BVgoKmAr)UUYwK|LVBX`Sx%1",
    "2m5cg`rOy&{9iz;&;E#W-~Pht|6gDKt>e%8`oF1>zyE*k{!@$Ze{=EuZz;b2t;P4ht@!@87vKMm;``rOeE++O?|*mk{qHHh|GmZc",
    "zpwcI_ZQ#)f#Ul=SbYD7itqn$@%<kuzW<}e_kXPT{*M>m|B2%JKUsYLr;6|Ybn*S4DZc-+#rJ=%`2Noq-~WZ;`%f#r|BJ=<f2sKX",
    "FBjkcmE!xqT73W4itqn=@%`T@zW<xW_kXMS{%;rG|DEFdzgv9&>BaYdulWA&7vKMb;`@JCeE*M%??0pX{vQ|L|C8eTe_DM1&x-H=",
    "dGY<fD8B!f#rOZJ`2JrP-+yND{l6)`|E%KsZ@;?s{yP-kf5+nc?^JyMor~|kOY!}8Ex!M5#rNO6`2Kqo-@i-o{ks<5f6wCk?^S&N",
    "n&SKKU3~w2itoQ~@%?Ly?_XDZ|8B+i?_PZW`r`ZdD87Hs;`=ug-@jM!{Tqw#-&B16-o^LtQ+)rv#rN-5eE;U+`}Z%t|A6BA4=ld_",
    "pyK-vF24Ve;`<LRzW=b|`|n?T|KY{=A5nb&k;V5PReb-^#rGdmeE+e<_a9e$|MA85KcM*j2NvIdLh=0%D!%{0#rHp?`2G`%?|*3V",
    "{SPa?|KY{=Kce{lM;71zsN(w{U3~vzitm4H@%<+i-~YJc`%f;u|MA85KcV>kCl=rTq~iOZTzvmiitm4F@%>LLzW?dP_n%UH|1*m3",
    "e`fLh&nmwE*~Rxir}+No7T^E8;`^UpeE$oI?|)(O{VyuM|HZ}kzohv7mloguvf}$+UVQ&6itm4A@%^uAVE^5>4B0MLt=@Ud+h@<&",
    "E>^GJdCNQZ*z)H)#SW`BuGwqt%BFQIYgX2+->`ON^X_XludLs1Wy7Y8yRCFxAG@UPhS)WAH;H?u?xu0C)ZHxBr0(W%@6_EQ?vuJ3",
    "<G!i8WvtEI^<At>-Sx3s>TZbLQ+JbCpSqjI9;v%o?3uco$A;A1BKAt%jj=Ixw~S4hyP=D{Q+Ivrle!yX-_+eC_DkJOV{__m7W=2}",
    "=5avkZV~rO-HmZz>TVeaW$q?j9GtrA<B-(d5QnDjCUIEmZW{Mb-Ob|g)ZILeNZl>s$kg2!N2TtTadhTx+Ql)cyFQLh-3@VE>TVLp",
    "r|zclfYjYA9+<kD#|f#sMLZ~VH^zfgcguK4=5E%-iK)9j9-6uv;$f+~NjyAtH;qT6?q>1G)ZIKDmAYHRqf>WdJSKIwjK^l~=3ShW",
    "y6fX{sk<RgPTfu7@u|CMJRx;AizlY;=JBM|-6Ecxx*Ovusk>!7HFLM<;%TY7KAxVs8{(AI-6Woox|_x`Q+Km?R_bmZ&raPf;yJ0i",
    "F`k>cTgLM;cVidNPu=zLg4Ep*FHGG{;zg;uX}mafH;b2~?&k5*)ZHRpmbx3`<*B=6ydrbA?BbQFyFOl(x*Ouvsk=$MCUrNB*QV}f",
    "@w(LAJYJu=Tf`eucVoOUb+?Q+CGPsJi&MAU-TF`7^?$PexBT0@Z2$lO08Q)W3;hoO007PR|ET`~005x*{$J{U0001Jz5f@T{s#a6",
    "fad$Z*Z%+j0MLB@5BeVf005fr|B3zw004mI`+utc0RRA?`Tn2je*gdgXukjF`X2xQ0GjXrh5iQs0D$KEf7Jf~007W@|1b4F0002A",
    "-v48#{{a91p!xpq^*;ar05sqKgZ>8q0D$KEf1>{Z005x*{-5f90001JzW-<X9{>OVn(zO){s#a6fad#uq5lB@0HFE)AN4-~001=K",
    "|4aQ300023_y4lf{{R30(0u>*`X2xQ0GjXrLH`2)06_EoKhggH007W@|4;Ql0000q-~TiH4*&oF&G-LY{{sL3K=b{-(Ek7c0MLB@",
    "kNO_~005fr|E2y1004l-^<Ag`0RRA?`Tp<qKL7v#H15r-B6f-$R&89f*V>g$>sHpRtXscf?aJoe*KA%{zu(G+O&fPx>ANA`lDeD3",
    "TT^$_cw6dj7H?18&Ep-ZyG6V+bvMSlQg_REcjm6|;ytOmKHi(U8{&PbyGgu1bvKO<r0!<%!PMP6K9ss!#D`ONV|*law~UWw?uITt",
    "mb&ZX<EgtLK9Rbc#3xgC)A&^CZWf<T-Ob}Osk=pdHgz|~=Tdje_<ZJW(#022cYU0ex*Ot)sk=#hDRnoEFQ@Ki@s-rwJieN`Tg2B=",
    "cVm1#b+?RfWbUS2d^2^|$G1{<Lwq}RH;M10?xykG)ZHvjPu<Pqd#Srcd_Q$J#t%|=%lKjDZq~(*Qg?lvk-8h=$EmwX{3LZZji09O",
    "X7RJs-8_Dtx?99AQg>tgGIh6%UuEv*UHm$A*T<QuyCHs)x|_sVsk>>!>df6NR;BLdu{w3Ph^<n0V{DzeTgHVlcZ)7AoVx4dBB{F}",
    "wn^Ph;-aa$X>6Oio5jUack|dTb+?F%r|!nMMCxuCm(1LaU0f=4*T<z(cSBqzbvKF2rtYS3xzyb(E}y!a#}!g{i@0LyZj39X?v`=o",
    "%-yn!tEBGw*gkbP#8p#wlek*yZW>ol-OXZ$)ZILGOx-Qw8mYT6u9>=9#<dc6L)XQ%Q+It_Cv`W(b+_D&fAVhf2mQaL?LGew0001u",
    ">${2m2LJ$o=KFuD{{a91p!xov>3;wK0BFAd=lUN2005fr|Aqbs004mI`+wB`0002ceE%=?KL7v#wBG-Hr~d%}0HFE)@AW?b001=K",
    "|AYPq004mI`+uVU0RRA?`Tn2ke*gdgXukhv`X2xQ0GjXrx&8+L0D$KEf1&>Y005x*{vY)}0000q-~UVf4*&oFt@r=X>3;wK0BFAd",
    "d;Jdp007PR|DgW?005x*{-5Z70001JzW=BC9{>OVn(zOa{s#a6fad#uuKxi50HFE)U+8}T003yd|401~0002Z_y1D=0{{R(>-|6J",
    "^gjRq05sqKz5WLP0D$KEf6)H`007W@|4;Nk0000q-~Utn4*&oF&G-LI{{sL3K=b`S*Z%+j0MLB@FZ4eE001=K|D*l~004mI`+uqb",
    "0RRA?_5PoB`X2xQ0GjXrUjG9C06_EoKj?n|003yd|0nt%0001*@BgX(2LJ$o=KFu9{{a91p!xov>wf?M0BFAd7y2In005fr|55(~",
    "002Pq{lC=z0002cdjHQl{SN>D0L}M*um1r60HFE)AM`%}001=K{}cTW0002Z_y1J?0{{R(^Zh^5{{R30(0u>T^*;ar05sqK3;hoO",
    "007PR|ET`~005x*{$J{U0001Jz5nN({s#a6fad$Z*Z%+j0MLB@5BeVf005fr|B3zw004mI`+utc0RRA?`Tn2je*gdgXukjF`X2xQ",
    "0GjXrh5iQs0D$KEf7Jf~007W@|1b4F0002A-v5hE{{sL3K=b|I>wf?M0BFAd2mKEK007PR|3v=-002Pq{Xf<J0002ceE-k%KL7v#",
    "G~fSo{SN>D0L}ORLjMB*06_EoKk9z~003yd|Cjn700015@BgvW{{R30(0u>*`X2xQ0GjXrLH`2)06_EoKhggH007W@|4;Ql0000q",
    "-~TiH4*&oF&G-LY{{sL3K=b{-(Ek7c0MLB@kNO_~005fr|E2y1004m2`+wQ#e*gdgXukh@{SN>D0L}ORp#K2?0HFE)pXh%8003yd",
    "|EKyN0001*@Bf+p2LJ$o=KFuH{{a91p!xn^=zjnJ0BFAdNBs`~007PR|5E=0002PahOX290002ceE;|Q9{>OVn(zNX{{sL3K=b`S",
    "(f<Gd0MNMWt&Z3!c38D>&0cF)HmzG(v$AgehP5l3cVDx4W&M6D8#Zm+ZDr`Du~X`97S~VR&Ep2CyG7hEbvMS1Qg_Q($=vl_?3}vm",
    "<Ho7GA-dGvB>L3dG=|jOEGDVDc}!Dxi<qVE#+aw>ma)j(4PA_>yFQkwyCH6px|_sJQ+Lz2S?X>UH&5No;})sAMcguVH^yJ3?v`<@",
    "%-y7mzfRrt@i(cvA^tXXH;KPX-A&`~Q+KoYht%CXZk@VY#6PC)#`vey-7;>Ixtn(J&#AjU{v~xc#J{HQCUM);-8B9!bvKKDPu<Pq",
    "cB#8X+&*<T#vM|3%eZ6aZq~(}Qg?maIdwP0T~c?GxNGWe8h1<G&EoE<yLsFrb+?FJQg>tQnz~!YJu`RnF7B1O>tjvoZisuQ?j~`c",
    ")ZH}ho4T9D+SJ`V)}`(iv0LhHjNMar%UGYeTXeBU>aLGHQ+GpbNZn0huhiW%Hm2@ou_<*okG)fOi`XZ1H^#oHyJhT`xf{FKoVx2{",
    "|J2<O2c+&Malh2vG!9JN&ElZc-8>FX-7Vsf)ZG||rtX$;Smtio#r;!veH@;;8{&x6-6W1o-A&`D)ZHwOPTkGpnAF`Oj!oT-aa`(d",
    "8OLwAi&g*i-K6W9?f)%p@A-cK003y*(9QHe0000q-~V&{4*&oF&G-L8{{sL3K=b`S>VE(L0BFAdm--(7003I=|Gv}z0002ceE;|Q",
    "9{>OVn(zNX{{sL3K=b`S(f<Gd0MLB@PxU_l001=K|1<p$0002Z_y1h~0{{R(^Zmcj{{R30(0u=o`X2xQ0GjXrrTzy10D#u}f9Ui-",
    "0000q-~YY-2LJ$o=KFup{{R30(0u<-^gjRq05sqKQ~eJB007PR|4jb_002Pq{Xf_L0002ceE%=>KL7v#G~fTD{s#a6fad#uss8~0",
    "0HF2$pLF^k0001*@Bd!^0{{R(^Zh^Qe*gdgXukg^`X2xQ0GjXrss0B50D$KEf2RKd005x*{-5iA0001JzW*2c9{>OVn(zNn{{sL3",
    "K=b{-)c*hg0ML5>Pdoh&0002Z_kXYd0RRA?`TigDKL7v#G~fRd{SN>D0L}ORRR04206_EoKhysJ007W@|IhV50000q-~S8!4*&oF",
    "&G-MP{{a91p!xn^>VE(L0BF7cXPy2B004mI`@h%!0002ceE$#n9{>OVn(zOK{s#a6fad#us{a810HFE)pXq-9003yd|L6K20001*",
    "@BfAV2LJ$o=KFut{{R30(0u<d^*;ar0JPr!^G^Q*002Pq{om_<0001JzW)dP4*&oF&G-LA{{sL3K=b`S)&Bqh0MLB@&-6b4001=K",
    "|8xBh0002Z_y0ow0{{R(^Zh^Se*gdgXukiK`X2xQ09x<=MW_D(005x*{_pia0000q-~WUD2LJ$o=KFu5{{a91p!xov>VE(L0BFAd",
    "XZjxi005fr|GEAL004mI`+uST0RRA?`TigEKL7v#G~fSA{SN>D0Im1`*y(=&003yd|9kxp0002Z_y3^(0RRA?`Tn2ie*gdgXukia",
    "`X2xQ0GjXrnf?a=0D$KEf3E)l005x*{$J>S0001JzW+!44*&oF&G-LO{{sL3K<oX#?DRhX001=K|GoYP004mI`+v~?0002ceE(1M",
    "KL7v#G~fSI{SN>D0L}ORO#cG_06_EoKiB^N007W@|1b1E0000q-~Xfj2LJ$o=KFuC{{a91pmCF~)BgYf00000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000002M`J4p+007kE`vU*~0MMLMj*QrPOXr_>=4pGJ_c*uwSH(8xygv8kwr8w5=k7eKwme?F",
    "`hx%b!H&Q8{_j5jU&aO5|C-|aUt4_t>x%DxeewNoD8B!V#rMCd`2JIi?|*ag{ckD0|E<OMzpeQGw-?|4j^g{@S$zMyitm4S@%`^9",
    "zW=?&_rI_B{`VK(|AFHBKUjSKhl=n2aPj>gDZc-s#rJ=#`2LR<-~Wl?`#)KH|EG%Y|8(*FpDDiov&Hv+uK51X7vFzc@%>*czW+<b",
    "_kX$g{;w3@|JCCAzgB$z*NgA}M)CdMEWZC+#rJ=^`2Oz{-~Zj>`%f>v|9i#vf4}(t9~9sJ!{YmYRDAy##rOZX`2L?1-~ZF%`+rt^",
    "|Idr>|3&frzbwB0SH<`Ly7>Mxi|_wU@%?8N-yd7m-oL8&{?*0zZ&iH%*2VW<sQCU17vF!8;`_HLzW<`d_itN#|HX>$->&%nix=O2",
    "iQ@Y&S$zMcitoR4@%@)6zW=ht_g}8~{>vBNe}&@vuULHlm5T4ba`F9FDZYRE;`^^!eE-#o@4tHS{W}!jzhm+J*C@XKn#K2DtN8wF",
    "7vF!K;`^^#eE;=|@87BT{_7Xte}m%tZ&-Z)jf(GIDZYQ_;`?u0e1BJbe_wq6P<;QS`2K0}{j=ix=f(Fgititb?_U<*f0N?-Z(4l+",
    "&5G~8dGY<XD8B!ejqE>r;vd@|=i49W+y6i1|9U?F00000000000000000000000000000000000@P|&l>GGub?XNbz)Ol~Nir@VL",
    "<ny`e_PgwQn?rAV!pYm;c+(~CcIegqvpWC)00000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000002sKiIK<6(^!74#4+L{+f*&*wS6a7mzKq*2#dd",
    "C@3g4f>st{W1C{1AcYSgf<A%IU}>ekfb1J+VYS5)&m^OpxN9Mzgys9fk2`lxE}09H;#>d#000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000;J@gn^k$UO`?$Q;",
    "OKH+s+%B5@yvQlNI68P%C#Bi!{?}aJN{jhIZpMvfvJ*oUxf<Eoe)RbE{@v-z?cL|2hx-?I|H)>qpSHbYxoEXJ-CqCPU}JcGbCly5",
    "hfS&8$KYElwU@sBCF)!4#rQUIuba}VR!UEzw$(rF_sf;p<@n^^Jn7Bh*?NsWb^Mh8007om-La0FKE2jm>3}bNETi`yN2<uXd0W3+",
    "zcQ_-Ia17TPa?<lNqYLZjGlQMsk%Ro2$mYfe6&|L=s8kErujtuLOF=_k!mpS!GEbAJg6J^94UtLK0WHarTVQ8<z}ppRFOL;)*rt1",
    "1^@s600000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000006+Bn*jg-0B4>P5C8xG0000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000003a!%vRj^%k=;N0KhtO0s;U400000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000000000000000000000000000000000N>fMf7K|WC=S5)&i-|?W+A1C;tNO$tz~vVkO&Hjji8l<*w}87",
    "C)mOV5J8{7XGm#fd;!TDXkld$HfMInWMg6xL|DT2EkEwud-k$(VYWB}000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000002M",
    "%Il}}ag@^MxV+O#Y0_CN7fp^Ya!PLx4_?<vX*PTEBiBo5F<;2dxYkUzVyGgwBU_u#Up&}-G<~<Z{buxR_xkpKIn3Sjj&~v#t#+r|",
    ">t7kH4X>_`a@^yvDb?o~{A{K6($~L7eWSe?KSdsQQ+nS@>1EV5`se+Ad1`huKKU<qdT)5S9;2@ve<c6_fK^s^tmCFnuXRs#z&G~G",
    "=>5l$DzZ0k>zC`dru8&Oiuv*+a#Ek9SKrF$na7c;`}-BaQlpp;@7E1_jueq;K2yI|4q|_#8q9m}Kk5fh>jpkYis8IZk9u#ZzVoGA",
    "kNuG<^6<?5UmrXH0000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "00000000000000000000000000B~`$W37MO4*&oFtSWCn0000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000000000000;HVwDSB)YH!vK8F?5~?O3n@($Z$MILEwclHL{Ny>1Y%_&Hnv;j3byb9M9?en8Z52U8<5<A",
    "7FHHv^Udxg+5A{2h(A2f@^a>!Zx1^MW{YnC00000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "00000;EaAsZ$>G-kIP%VlqQ|Ua?#}YBB%7?VE<X2lxDMsUvs^b7W0MNj4RD#BZew+GqSP1`}p48gXzol&F7<?y{ntQ<uJD|I^Ky~",
    "wA!6+uYYN<GQ7Mx%5jgwrc|F}@U4~FOJDyI^|kh5d>h&Bru3?n(vzsI^)LGU^3?2leDV+O^v>}AdW=4G{FMLz0RCom$2xBM^jh~+",
    "2Yl^g8NL5FQbpd)+xq4DjcGm2kz&3)iJa6Y>FMV(dggJY>K?r!SZWmW!QHw+&ygZB&FAV@%0cXpRD*dBex|<vsBYkMq!`Zo^r-ii",
    ">RTVm)z}}YBKObj|Nhz&00000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "000000000000000000000000000000002L4cC7UadjJ3cfPaBEAOHXW000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000",
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000KlJe2=a?F",
    "(*",
)
EXT4_STOCK_BLOCK_REFERENCE = zlib.decompress(
    base64.b85decode("".join(EXT4_STOCK_BLOCK_PACKED))
)
EXT4_STOCK_BLOCK_SHA256 = (
    "129dfe3d207823652d39cd935dd9cce6efaf191e48c7302a8c4917462880059d"
)

EXT4_STOCK_BLOCK_SIZE = 16384000
# What two fastboots printed on 2026-12-09 for `flash boot_b`, `erase boot_b`,
# `getvar` and `reboot`, to a stand-in for the Dot's loader on TCP, answering
# what it does not implement with `Variable not implemented` or `unrecognized
# command`: Google's platform-tools 37.0.3 and Arch's 37.0.0p1. Each is
# fastboot's exit status and then its output.
FASTBOOT_SAID = {
    "37.0.0 erase refused": (
        1,
        (
            b"Erasing 'boot_b'"
            b"                                   FAILED (remote:"
            b" 'unrecognized command')\n"
            b"fastboot: error: Command failed\n"
        ),
    ),
    "37.0.0 image missing": (
        1,
        (
            b"fastboot: error: cannot load '/no/such/twrp.img': No such"
            b" file or directory\n"
        ),
    ),
    "37.0.0 took it": (
        0,
        (
            b"Sending 'boot_b' (292 KB)"
            b"                          OKAY [  0.001s]\n"
            b"Writing 'boot_b'"
            b"                                   OKAY [  0.000s]\n"
            b"Finished. Total time: 0.001s\n"
        ),
    ),
    "37.0.0 write refused": (
        1,
        (
            b"Sending 'boot_b' (292 KB)"
            b"                          OKAY [  0.001s]\n"
            b"Writing 'boot_b'"
            b"                                   FAILED (remote: 'Write"
            b" failed')\n"
            b"fastboot: error: Command failed\n"
        ),
    ),
    "37.0.3 download refused": (
        1,
        (
            b"Fetching super (offset=0, size=100000)"
            b"             FAILED (fetch:super:0x00000000:0x00100000"
            b" request failed: remote: 'unrecognized command')\n"
            b"Failed to fetch first 1048576 bytes of super partition\n"
            b"Sending 'boot_b' (292 KB)"
            b"                          FAILED (remote: 'Write failed')\n"
            b"fastboot: error: Command failed\n"
        ),
    ),
    "37.0.3 getvar heard": (
        0,
        (b"product: cannoli-bcb-1\nFinished. Total time: 0.000s\n"),
    ),
    "37.0.3 getvar unheard": (
        0,
        (
            b"getvar:is-userspace"
            b"                                FAILED (remote: 'Variable"
            b" not implemented')\n"
            b"Finished. Total time: 0.000s\n"
        ),
    ),
    "37.0.3 image missing": (
        1,
        (
            b"Fetching super (offset=0, size=100000)"
            b"             FAILED (fetch:super:0x00000000:0x00100000"
            b" request failed: remote: 'unrecognized command')\n"
            b"Failed to fetch first 1048576 bytes of super partition\n"
            b"fastboot: error: cannot load '/no/such/twrp.img': No such"
            b" file or directory\n"
        ),
    ),
    "37.0.3 rebooted": (
        0,
        (
            b"Rebooting"
            b"                                          OKAY [  0.000s]\n"
            b"Finished. Total time: 0.000s\n"
        ),
    ),
    "37.0.3 took it": (
        0,
        (
            b"Fetching super (offset=0, size=100000)"
            b"             FAILED (fetch:super:0x00000000:0x00100000"
            b" request failed: remote: 'unrecognized command')\n"
            b"Failed to fetch first 1048576 bytes of super partition\n"
            b"Sending 'boot_b' (292 KB)"
            b"                          OKAY [  0.000s]\n"
            b"Writing 'boot_b'"
            b"                                   OKAY [  0.000s]\n"
            b"Finished. Total time: 0.001s\n"
        ),
    ),
    "37.0.3 write refused": (
        1,
        (
            b"Fetching super (offset=0, size=100000)"
            b"             FAILED (fetch:super:0x00000000:0x00100000"
            b" request failed: remote: 'unrecognized command')\n"
            b"Failed to fetch first 1048576 bytes of super partition\n"
            b"Sending 'boot_b' (292 KB)"
            b"                          OKAY [  0.000s]\n"
            b"Writing 'boot_b'"
            b"                                   FAILED (remote: 'Write"
            b" failed')\n"
            b"fastboot: error: Command failed\n"
        ),
    ),
}
FIT_D = int(
    "83770612396893488838889438817013918313809550743219158826828690993812"
    "92350090659397015507055124710652947017246673198294047459090107605226"
    "45013116269689105172073868639193040718301235241974921220674450526607"
    "84654835792058370002761561948787205916821083585250472839084646250945"
    "0862060457665285241872163733877313"
)
FIT_HEADER = 56
FIT_KEY = (
    int(
        "16738032392241489567177735218751954769915050387373030524493511956"
        "2851145349966934421404050570642732336033130882689450182008636094018"
        "94016032385549075187467729241533652745816241945448785212619022105898"
        "47207055260467266709451174045640168822362757377415942381331013848133"
        "46422592828787885490362930001966009687239"
    ),
    65537,
)
FIT_SALT = b"firebreak's test salt" + bytes(11)
NEEDS_SH = pytest.mark.skipif(
    condition=sys.platform == "win32" or shutil.which("sh") is None,
    reason="the device's shell snippets need a POSIX sh and its tools",
)
REAL_USB_DEVICES = identify.usb_devices
SQUASHFS_PACKED = (
    "c-rlnbx>SQwBYZ+V1o_rFt}?75(q960>KF$5<IwjGPrAS_h7*_!6CQ>2~HrmBmsg;SSH{1ws!y7+S*s|kF9#AW`5msPWQRpG",
    "u?gf>1it$Czk;f0003<LHV1a0|Y=P7zBXt^KU8o(2y1_&c6kKM2>$_@qa&qiT+8|ss2f4SpP{w{w)VaAPcZH@ZRPk-8X=MUK",
    "Cd=bC{ExwW$s4m9v9~J<P(v6ZYE8&d~+t;BM{=Lz-=0dV9gl94sLqAnMQC77o<^-2>9{f9vIc^<V<4{agP(y#L?$xUZk`*eD",
    "6~KU<&z0GOU2;O0&git^X#Q<CLqpp246fgLL4%TEueY|k@v@qd3JONr<S1sk$*iiF(-JfM#}_?h+5(d6r*KPi|M><o4TYq&p",
    "KkiesOW)Nf)CBXW2<IuBxVMY+d_G~`hy$hyV`ip7YHllJ)I^Y6#pMzuE^QxD-Drn)L+9Sv)p2SFj|8C&PN?uWQd`yjD6G8zk",
    "7b1}tBc-INiwAeM36k+Y?A()C($MT`2fVHjWu~dcXl4r)9RshML{q2n9kqNM1}bq#_XiGY$U_yAqiBmCh6v1UI8aV|AF6S!O",
    "h5N)V2a0r8KSB1CiFJd2vQgmqtbqj6-tati!YI>m&(oYh)?a)#WsLVwWBnjx-IH`8VXq{a()(V_;400L#p-WHJuBosS0(PCi",
    "#Gf@3%0R1Yb4HxRy^$8ZQW^1Ba0WL-mbxYhuKKc>UGro32aP7{}bh?B_x*Bpx_}e6QS6-5hmANH153eH5^`drrD^b$;-2)ae",
    "USVHY>sTxmcr-a{@c9T$qD(A0~s1@J>$!!T9A^v9V*Op*k@SxRi%mnY1mS@mWO)gY!RIFl#(??XLaB-Ve*`dn>ZM`Zr)5e;`",
    "PwfRf%d6(IK6d*RH-Op7Rzg@MIMe;0{vS52G{L2>P*H&h&I(0;~;<B#(?8p%ayKuvznew6_TMrx8zVVDLG)c0DF};qOkaq^b",
    "=2nnR)9T|%rCC|#sJKreJfjoZ9M~*_eoiK67IT%ltwgqox>@HDa0qqO`(2hn)Qom@(JA9PI1AfL(RIE}l9OiUL>Z%rMAx;Sj",
    "1Pv_8jJ5167T4CiJf4uWBYd&oxGnBQYPub=}x2PdbEhzL{am&ldo}KBg+?kgj+Lb--4sekcf&OOyw)8eZr2Zk2~SjYj8_n-%",
    "aciz*BHq@T?iZ(R;}85phYz=S(!@an^aVR-YCZXdp5%{RP)e?RuY|PW$O$k`kUK1jR=ACnP({Cn}XIKD|GLjJESjYEu97!q*",
    "*{OBKF-dXfPx&G%LF-VMw^uD@cyoV(eWboa@H$_kYb>dylH@Mb5uECm%fWt|3gWo%Q>y#FsEC0vT6JX8rgzBT(#tSfQtk4az",
    "E_dV)*oXQ&)4FyM(n<=*(ze%-|Dj0sgh2bhWRBuO6qZLg$74)3TH2_VxCFTK69v}LdJbe(4O84UViqEgM|97+)@}vxJI(v!J",
    "#`dotd5YtO_N+OIP~(MmeEW5Nefy^4n|;&b5BE>Y_8#}|zuDV6q;&k_!B!|^)S_<Q)}8u~dsBzy-A%RZhVy^csnf;c@}KP6o",
    "<CUe{c8>$*Vj2Y(6e#XEck&M>ma(gOT93@V>i<arr}1?&fUTpyNTxMxG|FI%?hamUw+{ar5bH-e)>|iOTJW+R9&1^VL#7q%%",
    "ubg5G5((3^0WVFUhzzR$6rFe3f_SE>bAlrkkyLQ;aQ*=#Mv}5Kxcj0cCbdzo^nMtQiza)y~P1RIWzL2xk0XOy&6ES)XLw)bO",
    "6LIZC?H`jxSL4b3>~yQUUrMX-JM7i+s%QbBg;&V)aal~{X2jB{Cry2tN2>i5<CnHw+qztkyK@|9X(w^a$JDByhD(-errh+^#",
    "2(O8-x%=8b6XnA5dNu*%XeP&gnBAR*hiW_|oif&?@#@cEX9G=?2*8R2roKkLNm7w8%DuP4%E_j;8lY>841yQUTVDExkGONtW",
    "f=tZOKbH+-+rP^R01f58jeiPDoN%v}lx`>S_>2dSO>Kzu090P*&E|`}><jCD#xtupom<#VX0-CD4^P@D!~-;`7U8it=+x5v(",
    "x8Us=d|m&&dF%J;69d5#pCuz67=TGP_Lk?wKx+Ry}-z`rro=w^e|aL!_8|~nE3PPhHkixPPA7{duTqO`(@UEVB8EBotu(Ok9",
    "tZzG06}+d%n4Yy#3jH@vf%`^9#c$g)l4q%nYk&&Q32eu49XxxHLIK8PU@;sAKj}lFb7bu~!Z~S@p{6s=R#pGDqk?dWHn|<t%",
    "t(E%s@YDEXQ9LwZRQ!oe+3c#Vx#0n!xREVKw5b&~*(W+B{H)4LBnnZQ{<>vxn_mXZntU9bH9T-XOy7x*ipK3bMG$!{ufu4}5",
    "I7((ZFd;Mnvn)2pGe$&ZeRoH!YC4QqLy8$CI0XJ`fG<^UY1p@b%7oOUybEu^xihhs=iFutu`SCkVuB#_0r)93WpY&w=oc<Ik",
    "Vj^3`IE~_cyLvJqT*l;)w$bR*-qynW7p{F~3SE;8;Z}}}wz|YJmB&S<%u+}3p%5nSlV{t3xM5LKJdS8#?mwl)2IqT-UTq?DP",
    "ZRPnj0EQ+Da>!`tNhDrGVxII@i5h$g{(_0qG|>GRwq{FP!r-D(0_MRE4}NgGm9wNd{<+lmR8JNn!##f+DTCo{8Gb9)Z+_{;*",
    "0he&huVuPGTa6$!lTTh}1-zKd&F@!CYdv_gdyiaNY1k!3A;&iCF>FZ3D7Yova$KgkwBs8eFx029EJ?8!F|DMR8KcH6-a0@x?",
    "10KGfUgE-Leg8$Jl}VT$16*BhdmS7i`S=oF)UFZONeyN0QwUf|dBReoAEdSJ$w=H)BW0%Jl9mSPm!!qt4Z<KR*nu6$VQ5Tle",
    "Z6UUa6icKKzN8idH4dEn)G&#-(32wU(4K;PthaO`UfMOs>$JQG!(IZfMLuXWTHHuD_uadnWCRxH(9r~2l@gi5qyRO``6PFB&",
    "J@^E`yKkWjV|v0<rd4jt`lR71eyvb5=tn@X^sqnONyDE<H;r<XSJr&m2M>!NrL5;Mh8iX0`EG4imp|!7ymOqQBu7Zetn|nDu",
    "K_C&oE`Q*Gd+mwEnRH=rBlUQu-Uprf`5>_sHpH)d8GTekQGA>54E1;ivCvP$dkU(&+N|!JO4d*7+=%WdFKe}Qi2ICD~@+{qG",
    "zCMgKxkFhr@bmsrmLGPm?+|dw6|aRTP(+Ei0zylQdZ)!9q81q8GHrUp6Rt{X<Gxlp>Loagc6i9UJ=AYO;gupI%4?=tsXn6#c",
    "nuM}uBmIWAz;MR$0h@#PD@KLH;Zeq@|g9%;03;=B8YCHt3&(u{{6dQ=odYHIv4))EFqzvG7Ip6sYeC(d9n65mLJn{j`R$MNk",
    "Coge7z66yspH5m;$7w<~1SCo*jl{asqpRI*t3|%JSSkNgiHYCpP*!HXzoM2w3_wcf=Qfj@@_=bll2(q`t8K)HunhYSS){S4q",
    "2>WajK@{xrZVU{3qj9244L68`M}O!JQrwWzt2Uiv;7(}TW)bCj6=Kx99wP`hBu@N7)gzG??JWOLhc7a_O<@){8uoNEiAUIzA",
    "oGO7N9lVJm720pazOkfMbUnvcMkwjaw#pN1oWN98%ugT#RI-re^Kf(IXTe8+<!im3DJg}fBHqYSWNOWUB4UMmJ}<HoI<Pv@k",
    "RfsRn8sBjLn6N+H$$c7%$y=fhzmUVsFBPRjwW^7p3A#B@k}eb`4H6_WHZrr2diovGIHc9KG&3;k`|g5l$WEsay<h$HeNH{vN",
    "|VgY^|gr56^3nu4(#reYB4h=K0ZDD5bQ<}6os&=-1<m^Fmj@`(0l>uc`Vn1cz0lEPqxoe%DKAz7DYPn_9`IiMb-6m{<L1G?s",
    "<d)<Not4yntdEpV1pZ1{yu<*2o0V$FRQ|^bF8`+w!4Hu89yMikQk5OW)M{|v=xVT6!iBGXcGK`7Tg$P}bDGPZ!X_75xEQ<6|",
    "dB=F75{_n8r}d^T)dbZE1Hlw(QV&bp`TG&{uT?%iGY{RKI!C#Pvkb)Djj$}jhBkD~4@&iz<CL8EKa6MT+#3mKr&^%1gf~-uV",
    "@oD1dt2%!9?a#PELj)AD9cWOQ!w!n)DvFJY<+Yg^j)yfC#MILz4oxC5d?FU=^gJLP8xbt|Aj?%;$<v&n5y#{HMW5gU%qZ#!$",
    "Np@^0dN<UF%#g#GV`&SPwe~$U}7S13faIRu?i4$1-rDJ!;KY;u&VB7Fv#YqtNB(OhBNw4f<nFnfLkT>ho#{n(e{}I;3*$J&a",
    "?8WOyuw91VtXp}{`?5n)A)9=h80bPWbs`|(T>@<+xMH*@eP4^bqcg>MTzg*v|syp&fX4BAp00N5U2l%7<BmPflsp_w=_rJFf",
    "QG8-e9_V1oAnhKUv6bJBc$)Nv9g-O<Tzt*bI6}L8c^W#l`n%xqse0y}GHN8Dx0hKXeIJXF|Cv_1oqEA@KoJ(f?@Rh}vB9O^%",
    "{uiU<J}F7Lr4C(kugY0)i!z?#FI7o9JwJ|J`U)u?)U^0%NMky%HSHd*Ix?vt^UgG$JB}2jp448gEua_m1Bh!mQ_iRUib^jj`",
    "2*T=bN8Q-`^P1Zmd*0(PCO@-DVaHWyO3phe)QLavfCehnv2IS(@nq5i{*6kItQyNOxbctk$Elnx6U^f3D5+>BQ9JbU8f4a$l",
    "O7-(<g?L0)*A%1CpA{^qzB2<l<2tcx5Pnq?EqFr$yn;a$nKgn)Tla>GEr7P~rC9-&=slbdo8v3l$IM{L$dRmgCtY(v7I2Y#1",
    "5FAjHR|7bjcWB|b|yTtck$gm(~4@$Nw)aYUlrq&+TCG+Ha;$yvI&s7mVjyYne24a;S08=Rk>m#Sa*^yUvf|JVx{n{|rQw}J@",
    "B7lh>{>xU<;m;if(l)G#MtgLw$9}2s|M`>)t*vcXc%DTT)J?FAyb#N$-Rn!{1wtBhsb$^eAhwxjb)YdL$KR;m=1*yDs9uG-<",
    "iu!kpxRLlAoaW+OS`f>uOU5VbGWz{$IsSpo9_eH@u`|T3p~w|CT5M5P80J>JVeusYPzy10L+6S&Ro>o*wt;S$sf_uJ)n%@TX",
    ";XI-Zk$2w5jjY{EN!wW`vF#QtLR#g<86MT5!~0CmLeQ3)x9Jb=5J0w#qQJ1IyMbiIX?4batA$<T}ajpV0MoxHoM|9QME~j2q",
    "oZ@ST8A2?L0fpW(=q-tl08?y|DYcb{1~-F2})b8;67>iMA~+Zs>4!LmQOSi6a<W@rYj%i(lAe!lq%dMm`V!F=$<a-NC9uX<#",
    "ZE7fZ)j#jN~`OymPz<%MVpv?S5K$PKaj?G!Q8OGu+#(z^q{JUX@`Ph14bxY~=!`H{#XwXEfpZr2%+4C8Ewx%BmxD<?|9kKfm",
    "L1gADto5e<p8E4?8xjC<p;O%KMUesH1NJ{5(YSm}`dNR7qPhs#K{lx+%JOA$^jWAeyrt^{ER<`Y<*&^y4?PdM3I@>nu69+MY",
    "Oi}`HrfA6{OgJg-K9^wmc1S!Z<}pi&n~|(r<7HTq73ixsAgS$zHiodUF72`y4siRx&3`1Qm?Svzxq3g1%sSVpaC>VxcwDtV)",
    "jHtjLPE-vTS(WE>&V$1FIVeiDG!4Q5v?(1G!sVc@#K*Ifi3HTPlCJUgU+79@8O?p_o`!(7t0<jljTELG3%fDTGqXlC4;@3F=",
    ";L^{rz)JhwztFG#{n+ZUE0|ckNafPg8<}d=KI69ve(GUE+@~{V&Q1EkvdvdusT=%byXwnssQJZsqd{vUWLv!@P~P7+$1dIoc",
    "*`{%JT>>eDWOu<1+r&f6XJ4i7Szif3nT<+y;r&K`xRZC1da-!u}yX)g^{)9SF&8s~Nxtb2c3n_2gDv@<4$_qSF%vf*H=S{-c",
    "MuP0M}oyTu#TOrY}tQYz2L`M)^IOKK%J)~Nm(U`l`HmN?{H8Rxxk%jaJ>a};Xpe|05bX4F=*^K?t%mWT>j^FYC5aE$fspGaw",
    "$PSpqm-oUF|A5N>*~S6ra7lnddMuz21cU&1HWmP^4!H$(2gm?YD5wA!3`WC5$H9PN5@V4=sIg%<Ot@@#T=;xYK>`s%aUv;VI",
    "TARjGMO5=7KJXQA(aWW8I2XKEuACGmEM!Vml44f#2m&F#Tv(!$ezlP$(hSl$X&uy!CTE&&)+Q2`k+&=_u+uhi138SwCLQUC9",
    "zfUjmJ9@2a<<UC(;)(H?jao4lIwUfTIY76F(tWqJ9cfW>R5$#-+-4f7=t$5Z9E_lGBFkC_h)z)zZ_|H#9IYG&8a?wteAf;`-",
    "9_m9HtnEXX{}BFZw(D$zRib*4?OZJ}L>eT74{W4%+ebE`|IYp>gY`-sPc=d{<H_ma=5?}p#bn}fH9h!g*dfSW)7B?ugh8G;i",
    "E4I>UGkD!i(MKMLQ#c;*)#R<lXB#6J0N|Z~2Co89@rD~<=rW<CMWSV7JW!vUB=DOy2=KB^P3WJKmilg4gl_Zv?mSvXbRuq0H",
    "sjR4~uCA|Xu5GRBtnY0YXdG#}k84}zJ}!M)ZQW?wX+P*V>^$kZ=)UOzP<z3jG5c`(p##K&<U`cMuo0$FwlS`8z6rrEB9r1%Q",
    "qyuX@UP0VYI9oix(kMjCQD|^Rx7sO99Lb}Jiq&{BQ}CI!?vQf<8~5vQ};6Wa}NrCl>DstRee~0)O_6fyYr;?bl_~{eBxsIa_",
    "(yBdi7@GcIVH*-5~%%1%Lqb62jaL$NUr~J9Gvp7>bGF=Pwg?h>Dt9z^quVz!J@qrBB)DTEAd533VB2ic!VupnfardwH>UF?c",
    "k*p5lacJi4CI!`c7h*$bX_@i#85#~0>?`M&EHTZh9nDeEb*yfNRXJH*}7qGDw;3K$6rKp8w<U3iD?ok13s`A%hMtp*@6)PD!",
    "79XXK51pd2e`|p4Sfq;wqW}@8umyK0S;0Fo-aN+?2C?MWD0K^9Xr~n(@017_`=)N5!$jxH`0P6u7092z0qJtVx?;e6MU9IiC",
    "cw9YQg#hR$5daVcKf)Bl5r;k|mLQj;mV!w$$*{?C$??exDu^hG!=;|cDZ!sAE32t!J=0Y+R5MXG)3DOC)pFE!)$x4ptBcSJ(",
    "hoC;GK@1yG){eyX_EW0@KuRvg;}+Ey+yNSt5v6U@9P1Z5!(s7Y5O^cCC62#4d)$~1J^^h6ZZ>`8&3e_1@^}D!SRLq5x*gSOO",
    "1f}GX<~(as}}P3x<e<iib&s%SFH=m7~<6wPJK*4dYDW%@VBM*(N$Bxh8w2_@*M#g3`k>qB7&M60=itGIMkD3iC?}DhjKM>Wi",
    "D-x0ZC4_LdElk5o*2n68|wTB=^H*{I#AJE%WwIBC3Sx@iVbTEHJMKjE}O+lbrAJE%KhT}<6<JzTwfp9T9w`o#yN2IYp}!^$I",
    "SqgrFS<AxI^U(6=0rfjDjXI#H}&ic+F=7Sc(7NeHpmJ?S}zh$oGt`&YSS+Cfr-mKqh-frFL-0j^P*dIBV_%Z!+?$^@c>e0sW",
    "&hLYh!_$+qi}RZc0QC}lg?Wv01HC2w^UuaV5P(<0Frdmo6OdB4D}xDxVuEBkpJ775^spPshPN}O&&SWugSgyJttC4rG<0&#u",
    "pzcuKjtZ#uIhPBOiIgDuR*~=wP&s`<W}?b$H(et-uwBZP#O7r#Ak4g|6qBI9zgnGAv4Qqh2i^0FiVp)3kM>?HyPDeV_0Qa_e",
    "UYhA??Pp==9Z?6OD?llQ?E6y9BlJ8h}H&KG9!z#}!Jg`x%Gok>qcg%VTCP`xzSpM5oO2>@8H!N54(S0;S*K1J<0u|E%IU<jX",
    "{W79Bu-KNJ49*>QK@Q)&PO24X^CL*)YVp$VdkV2EQ%VaY+@*vdF+xLSC+_=Zpu0y9D@B3oid5?4}BGGB58MG$2eRTOm`O(Jb",
    "7T_!A-zL24Wv4W|Zxt^t&wUw=ty_aKvbA)SxdzxpCcZqM6e?wsB!GYl6!xNzk;TsVE{9iQQKM|XESoB!-TMb)}zn-$0wOzFP",
    "X20&R?YQss%lWs<x$CvtojWRt2ZkrM7rr-<51B8OAKe?qx2y<Gf8Kxxfx<yz!IB}ep^9No!&M_RBcDeZM8AkJjkS!kiFZhFd",
    "FPSnlk_$@FeNlKGA%a!T}Db~MpjOCLC*W!^1Q12x`L*{PemQYJ@5NVhD*oGrpjk47C(HeT(8=$-mm#p`@8PE{<`6=5tXzFqZ",
    "zve|0B^SvR0}#x^~76)=thY-tGrI!o6ajCHrLi74KISVU))Mp!=2N?iU>Z)S?3b?fp+@|I*H!+rfhSCAWpOtvR==)k{}yYZq",
    "=?2YX9y0e(IZ0EYko^53a1fH?Nx{les*Swg>~!FF&!Q-kq@5|thk6ad4l2_~Tnf#epkkVpW;j&Jts^huzVDGkc1-^nD3BQBp",
    "TF}M*_g{hixPbM7(AIMb_wuKp8gmG-KIz>*)&uJ9%u3^uI8!~$ne2Poy<(4Q<+<kf><IeCr+_;x#gBe+<mElc*z*}G6GYrH4",
    "UN!o^>+{2hK!p7&*#qbRwp$Lq`+IGVkFK%hTe2v(kCifdA|y1G*ozY1)ZGUyymxnvc8m9~Gr{q?rv^$CFF`&a8<1EqLFsr@p",
    "RI+K69s=;QJB7uI&}PPfR(qvt9cdZ6XO68d&1r_MQD*8m>@zHnnebVx4y&3KlXt!_+jMNxWLMM1Jyo0#LRmXIFZJWnRXGN=E",
    "aQ}|MfYPQW7n1j}<7Q!H{VI=ej5Y0uRBt0+Ikj4QlR@5Kz|m;P8p$rSvUIP95hVzZXi5GvgusDJX}Z>aesKQ1!+-%uU8$73~",
    "0Mr{1d0w}oyjKd}E<>g_REA;vbA_4|8__4$v)Z|-n9Da!-Em7~LH(r!K18)tjul?V%74?8b8p7kl&*hQOT*)NSL37tfj((M%",
    "ul@CS9qEDHfKE$Nxl#kY_T$xi%_X}Bu+A058NL*~7ce8n5@wNE7cB-*<n0_W?JQkwz7BXxPd14IdSAmq%`dgDq6GwLb4w0HN",
    "hU)&ohkN6ToZ;z;Za?+7RcpH(qkhAJ-f^sNv$g0;f9dyaE0URym=#5gmw|6;Mb>0f7_4w5V`9n**13dLx&AgTA>DA>k}_sN-",
    "_Tx>G%jqIi=Dl=_S7B^<@`~Cz3J0D_91k5+N*geDm1d!qq)x}w0z-(BIm7Zy_%%r{(*D7GOc3yl4CvmR>5Y(zMjKAFv(a*x8",
    "&5OdaMe4_{6$;C<Z-p!?L>14!wL&K*xIJgPL;RUaM(^^5SRRB*`d}-7eke+eqzA<C00gGPUL4y%EC_<<{V`R{awAaGhE-9k%",
    "xA^TJ7cdB~=A;h2j2(6naZ5SM&JuX<r0wtU&bEtuo>S+3eQ@ZN!Pu5vrLY)L5>o&|nA0?*};_?~FIjMcCZHgy>(l9nB&IUgz",
    "#Zx}Y!94MlV8^k_ZjP+SEb!<Oyu)YOD^U{ki{td>|oEx8Zwk-RyNTQmb?CywAqOzfEX{%r&JkpXa`bCJwDSzB#dq|KoIehz#",
    "zu9XtxVgQ*+^dI$N5%BoK6>OulEN~#kb=5$J^|5mb&BS@%emHV#<Q6B{i3uhmDyP<p01)N8+<!mMm7$XlO==8CQ>d2vMj+5n",
    "*>A!E$q$gEvA=-s-;*)6@Sn9(tX{c+P)Er+3j~6;t7#G=F4;nT+_NODxQBT@08-bQj>n>Qo8v~<4ILf%;TpYS{t7T+Xe2;Z;",
    "jMOhnr>`cMBDsR*ha5W$YQeT+pK*dcM}8omZ;)GEJR6Ty@P;<z+(~xHt!#{|20G1Xkfe8Kyybf{W6B1L8dM-TmQPvYGko=Jd",
    "hs7N^feJoQcAt>5Xj)ZulvK>M#xySlHfLyAJaKYzXLR%EfTtn}fgVjA9|WOq<D&7m5cY_DZiA`$Fvp=rg!6RcybVO2O&Fww^",
    "g`EaFXVf|}V4R7dRDQ86a$6&=s)(CuL(6%*Wq-->OU@~V&EhqfoAay|bO?bsp@&Mc@+;${!fFqkJ+4#w;lF#wIWB5--PGWn9",
    "e!`<RqI>&B;T3!GCe}JkHacQ>JxWb4bT{j<ISuV!n)kfc`L0s1H$NN@aqd!<^+LL6pQFT?IvUcXsWyK?k(4@G=-sRw;W0ctw",
    "h$?!bgl~D6i*|r%!sQ!BGmZK0-Bj(%=Od*PveCmCXJwKqSumAYwZ|p8NUE#cf4nh+q=S>9*X>MMQ1hYTTSdC%XFL#csF_ldG",
    "`H%=k#x)R8Jbq1t%=!k2L=5@9Fv0j!{{t+&h_8(3Ku9Qm`FK=q+5LDSfPzV(%wnTN6TI&XCAuvOtADHUz>wuwXy9=n#e1C~?",
    "kz-Z?J6vu%CXJF57&O|i8?Q7lvOW2B<!r(c-oKL)l?$-`-YntlfchsEA3TE@Lva{kbsux4z9dc9kD;tn$PaSwu{E4BqE9){%",
    "=h9PTi2E#Fi+O>3eYrWd|mR{Jod0tj*uqzGe(9v_uCL{U``{3RYl+!~<?<bClvG2t2bM@RzNq@&>@cowpUn*2pjg@HSdgHEp",
    "@@08~)slCI$iJ|J0EP)VEv>1c>f$UEMFtE^jca#A($a6#Ol0thQ`v&*N$24HUrf55bRp4wk8mX7@8SRMKM-(_&VMl=r!n#R<",
    "FO;E>B#h%|Ife`j0$*%5bA_PwcqMB;vDpgDhQ{18+9Bb8{d|0PGZ8Z6RE8d4kG@mZM@g+NUS2Yv#8@d*+Y*z%@Sr4|0AN%rU",
    "sH*hNKadau{l5cT8HPcT9<Ul2}FdK0hNc<VW#umax6Wus^TfkzWv`Pwo^vbgN>&7mB^IKm&bim5C?O4a^2MPtAIOdY~34dA2",
    "BZG>HCs_@UaPGJo%hVt;3f=&63o%$tYn({>cB#)BeukNTdd@;_4zadIZWnF>9{em8EM`sinOFE3fKT@&AKS@7-`E@k^y>Q~1",
    "R39+ry^bPsFE+j?KrEI%m^1FKMN|g%ISHzHn9M!mwt^vKKM1{DlL`+#Ju*VhP!DS|eZw&m$r(x>v6{0S<Uez-bFw%sQKV}Oi",
    "Z=voT?9XVB3!a%&n(UUD=U}fO<qQrE&M$13taX3L!uqFgK&G~v@W@-pxUz5f{n2;JR#ysM@xI}ZqkMx;)hraB#Ftu{hpoTar",
    "&pzawJtsiw>B_V>3`}29r|i$lcK0UB{HesQ_EN$OQm-?JW#eMuhYs=yC4{!lpR))EpE2?>fJ$)Equ#`UavpM>;^BvjuT#N1D",
    "h{EnA!iyyPCvLiuEgb)azT~xgy(8L(Ad!TkUaV=+KOqM$SU~aozim6^x%5X-aW_QL|@l!XHyB4jGB4eQWnWo{1(xJs8C1Bje",
    "uj_2k^SP?mnbj`iqfYpk)kVE>2sYcYGBv6RI1^$k}m=Fshdd2;8IB*br9F!gi24ApOas+dAX64h&8{6|9?{G-QkY-x>6)+<r",
    "c9f&3_A`rz>sDi$fx%0I^bPVTcpx{(<#gK32&_(2stIyEk>mghHp`9l~;-W*%o&lGRgoq<AK)D~q<N_C{;|9o$<Wm)8$%Un7",
    "Q+^&Fxwx@CCL2Fm5HY?&|B#g2P|i=_x5#kp7G9zWlk@!pTbRU%kKxM4*o+u3XU>cD82CmjvwRHwuFYI;oe-A|mr*SaGL!@Pk",
    "$V7_6{sca)KWK%Qj6b#$y4-+0wKgwMVH@`z~4^jv-Ft)BH5;nR6VOFeqE3E16&${$KP}L-WaY;6+!4|H7{&a)h~8@ySHBwN&",
    "HM+z0~pXW$v2V#iW&xKeVL?P*jA9<A28&=kY=KErGUpF?5@#Oj=(f?9xHSsEElD0w(a1W!3U(+E+p~80O6#qsa{jfs4k63c`",
    "qh@lj*dgE|QaM4o{&&{k71saXSXJxQg|(N3O2IwR(jbF?u{**m!~g|IsL2^|fQg~+i)o+ZU{A}UbW{t0Iw*r!mSINModHGS_",
    ";oWGCU^tbYZ_@~S^!TNbR1ID>zJ6`pFtn-iPF6E+Tpr$x4X5DVh`TKNTsQVi{v@SX{%>XmN6ln4#T&Q_6x0Vq1=84QS4OW{D",
    "cw`<5eIeax;3g^Ma|V1`0!{K`gmqKpp1<~O$v9f$?(?W4%W2d1HL~NB@Gibk6V>qve0$rw{n<7{VA}R^QpuD-#ai;1x5`sf_",
    "R-`qS`;G|j$O|ZxtDp9K7j*EXbeYZp{;s!lg2&+m3`t&kAKCLRLFWejivU8F#cJIYO;B-U^hCammY6ysh|~XuHX<u;6kC$yH",
    "0i#VkCEMNAPKwVe&^rSS?3>Q*lts)dIalK@iAVidKF24@vInoy^tS0E5pz5P3QmKVOWum3`DhTZwYpI-Uvd*V)E>o^|%r&D~",
    "?K(4dsayx^Hbuz-u(8-b(w!PZTdshG48Jl?dEa<hE<gxv<X`Pd3`J8e=E2UXIUp%(fBJ(Z*C?LXKPZ+ZUU&t2U$mCQ7emCQg",
    "e@P+iaNsqwxvzuz=*FCg-4KyjXU$2$vzrI*~LA|&(!0-we-#{!aT4##(jOM*NR#UL<=K~DrBdt}@pSi!e?4kH|7#Cz@+9mX0",
    "%m7;rg(pg;o!Se|d|-0f!#mtAoMAdWh6U!M8RHq<hzsI*lxu$koDq9kyde>tSvu78ODbK%iRVZZF*YPkxm56hW1(D&Q>8{N1",
    "d5RSH;DgC@K4(F?;*VR|BN9ik{`qX`hy_mTpN-1LyARlZ*qwh(1<HABNC!yaM@618;ri4`+dtkzqRwa7V`)E0B3+OX@Wn3Ii",
    "K*6LXDJ`Og~$4sL~Gk=kID*GzGep9C@b1*s{#7QLpq$f@0LUAb$(zAq(pwwbFmJ7)b5sT%?v5>4G!>=|bSI3nrwk2<azM3Rw",
    "f|Zw=sHOW6fSgo5Q!Ml&qWR$9F<k-$I#9SO91JaJ5j9Slae?)2f#(fyxXMKEh1uO*1IJyk&3y8hb8{x<Ay-?aYr?FrJB_t!@",
    "Bx1JXY@?sz)03--}99G0}@6n2b%puW=jm#m@3PB>gP1u1p_#P`k_sB-V7ztV=RsxYaB#e=uMPelYsYAjzpbaA)&ctw;>Zp9s",
    "=JlHm2^J)nkYGRph6F7V)JRYwL5>6|62wRlA~CX(A&lR3k6)el7)PQCiC82YkWhW~Yc%8eeXl?P{UwB}%RQj)mh-sxk0)U_A",
    "g4nw4V1Q_WAlJna?xjp42@*-5}iMxTNs3GN#WEN^utWXjLw;zvbGLpeuy^N0erI)j`a*IW5#2VE|*QdkspX}j`4J`o-Ps$i?",
    "{U)Dvh9Qg$<GL&^hD5E8tUP936a5yDx>JRbj(9Aat&6;L0_ly4pM+XPNasPKzQL^Y7VFyT9i~P0RrrR3HG2h$>gq^gdcn9k<",
    "0!IPI=axV?1nJ6l{nV7E&^k(Cr<@GV-Sdwj#iZnV)6Hr3>oF1OD9=v*)FgMq2ipvcy!3;~<bZ;WSky>cEVBp87Gx?ld&nTKn",
    "m!Q~K)<FVd7EZ)DDgQ-0P0Vu(k(1{{`0DzJpI<6AM3B(MFCEvf@IK3V1-+jT;F6nvk2NlTtx1DJJBmnlmXJY?b{#*WA{#*Wk",
    "kpBTmNt8b",
)
SQUASHFS_REFERENCE = zlib.decompress(base64.b85decode("".join(SQUASHFS_PACKED)))
# A small SquashFS image the reference mksquashfs made (squashfs-tools 4.7.5,
# zstd 19, as tests/squashfs_fixture.sh runs it; base85 of zlib), holding what
# Amazon's stock image does not: a file small enough for a short inode, one
# exactly a block long, a hard link, a FIFO, an empty file and directory, a
# directory of 300 entries and one whose entries need an index, an xattr value
# stored out of line, and a value two files share.
SQUASHFS_SHA256 = "5a68aea09017a2d41379162010e0209227c56d10fea669c6452c52c973a08f1c"
SQUASHFS_SIZE = 12288


class FakeAdb:
    def __init__(self) -> None:
        self.answers: dict[
            str, list[str | tuple[int, str] | Exception | Callable[[], str]]
        ] = {}
        self.asked: list[list[str]] = []
        self.raw = b""
        self.raws: list[bytes] = []
        self.sent: list[bytes] = []

    def answer(self, *, words: list[str]) -> tuple[int, str]:
        answer = next(
            (
                said.pop(0) if len(said) > 1 else said[0]
                for key, said in self.answers.items()
                if key in words[-1]
            ),
            "",
        )
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = answer()
        return answer if isinstance(answer, tuple) else (0, answer)

    def command(
        self, *, arguments: list[object], standard_input: object = None, **_: object
    ) -> subprocess.CompletedProcess[bytes]:
        words = [str(word) for word in arguments]
        self.asked.append(words)
        if words[1] == "exec-out":
            return subprocess.CompletedProcess(
                args=words,
                returncode=0,
                stdout=self.raws.pop(0) if self.raws else self.raw,
            )
        if hasattr(standard_input, "read"):
            self.sent.append(standard_input.read())
        returncode, text = self.answer(words=words)
        return subprocess.CompletedProcess(
            args=words, returncode=returncode, stdout=text.encode()
        )

    def commands(self, *, holding: str) -> list[str]:
        return [words[-1] for words in self.asked if holding in words[-1]]

    def stream(
        self, *, arguments: list[str], pieces: list[pathlib.Path], **_: object
    ) -> subprocess.CompletedProcess[str]:
        self.asked.append(arguments)
        self.sent.append(b"".join(piece.read_bytes() for piece in pieces))
        returncode, text = self.answer(words=arguments)
        return subprocess.CompletedProcess(
            args=arguments, returncode=returncode, stdout=text
        )


class FakePort:
    def __init__(self, *, replies: bytes = b"", short: bool = False) -> None:
        self.flushes = 0
        self.replies = bytearray(replies)
        self.short = short
        self.timeout: float | None = None
        self.written = bytearray()

    def read(self, *, size: int) -> bytes:
        count = 1 if self.short else size
        taken = bytes(self.replies[:count])
        del self.replies[: len(taken)]
        return taken

    def reset_input_buffer(self) -> None:
        self.flushes += 1

    def write(self, *, data: bytes) -> int:
        self.written += data
        return len(data)


class FitTree:
    def __init__(self) -> None:
        self.body = bytearray()
        self.strings = bytearray(b"\0")

    def begin(self, name: str) -> None:
        self.body += struct.pack(">I", fit.BEGIN_NODE) + name.encode() + b"\0"
        self.pad()

    def end(self) -> None:
        self.body += struct.pack(">I", fit.END_NODE)

    def image(self) -> bytes:
        strings_at = FIT_HEADER + len(self.body) + 4
        return (
            struct.pack(
                ">10I",
                fit.FIT_MAGIC,
                strings_at + len(self.strings),
                FIT_HEADER,
                strings_at,
                40,
                17,
                16,
                0,
                len(self.strings),
                len(self.body) + 4,
            )
            + bytes(16)
            + self.body
            + struct.pack(">I", fit.END)
            + self.strings
        )

    def nop(self) -> None:
        self.body += struct.pack(">I", fit.NOP)

    def pad(self) -> None:
        self.body += b"\0" * (-len(self.body) % 4)

    def prop(self, name: str, value: bytes) -> int:
        at = FIT_HEADER + len(self.body) + 12
        self.body += struct.pack(">III", fit.PROP, len(value), self.text(name)) + value
        self.pad()
        return at

    def text(self, name: str) -> int:
        data = name.encode() + b"\0"
        at = self.strings.find(data)
        if at < 0:
            at = len(self.strings)
            self.strings += data
        return at


@pytest.fixture(autouse=True)
def adb_home(*, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    key = tmp_path / "adbkey"
    key.write_bytes(data=adb_private_key())
    monkeypatch.setattr(name="HOST_KEY", target=fireos, value=key)


@pytest.fixture(autouse=True)
def fresh_session() -> Iterator[None]:
    ui.ARGUMENTS.target = TARGETS[BISCUIT][DEFAULTS[BISCUIT]]
    ui.ARGUMENTS.verbose = False
    vars(ui.SESSION).update(vars(ui.Session()))
    vars(ui.PROGRESS).update(vars(ui.Progress()))
    yield
    ui.PROGRESS.halt()


@pytest.fixture(autouse=True)
def no_real_cache(*, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    directory = tmp_path / "real-cache"
    directory.mkdir()
    for name, module in tuple(sys.modules.items()):
        if name != "firebreak" and not name.startswith((
            "firebreak.",
            "test_",
            "tests.",
        )):
            continue
        for attribute, value in (
            ("CACHE", directory),
            ("bootrom_seen", no_real_bootrom),
            ("mediatek_ports", no_real_ports),
            ("usb_devices", no_real_usb),
        ):
            if hasattr(module, attribute) and (module, attribute) not in DEFINED:
                monkeypatch.setattr(name=attribute, target=module, value=value)
    home(monkeypatch=monkeypatch, value=str(tmp_path / "real-home"))
    monkeypatch.setenv(name="SSH_CONNECTION", value="no real clipboard")
    monkeypatch.setattr(name="get", target=cache.webbrowser, value=real_browser)


@pytest.fixture
def adb(*, monkeypatch: pytest.MonkeyPatch) -> FakeAdb:
    fake = FakeAdb()
    real = {"command": host.command, "stream": host.stream}
    for name, module in tuple(sys.modules.items()):
        if name != "firebreak" and not name.startswith("firebreak."):
            continue
        for attribute, value in real.items():
            if getattr(module, attribute, None) is value:
                monkeypatch.setattr(
                    name=attribute, target=module, value=getattr(fake, attribute)
                )
    monkeypatch.setattr(name="sleep", target=time, value=lambda _: None)
    return fake


@pytest.fixture
def real_usb_devices(*, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(name="usb_devices", target=identify, value=REAL_USB_DEVICES)


def acquire_replies() -> bytes:
    return reply_write(
        address=gcpu.BASE + gcpu.Register.CONTROL, words=gcpu.ACQUIRE_VALUES
    )


def adb_private_key() -> bytes:
    p, q, e = ADB_KEY_P, ADB_KEY_Q, ADB_KEY_E
    d = pow(e, -1, (p - 1) * (q - 1))
    rsa = der(
        body=b"".join(
            integer(value=value)
            for value in (0, p * q, e, d, p, q, d % (p - 1), d % (q - 1), pow(q, -1, p))
        ),
        tag=0x30,
    )
    info = der(
        body=integer(value=0)
        + der(body=bytes.fromhex("06092a864886f70d0101010500"), tag=0x30)
        + der(body=rsa, tag=0x04),
        tag=0x30,
    )
    return (
        b"-----BEGIN PRIVATE KEY-----\n"
        + base64.encodebytes(info)
        + b"-----END PRIVATE KEY-----\n"
    )


def aes_replies(*, address: int, data: bytes, status: int = 1) -> bytes:
    return (
        clear_input_replies()
        + reply_write(
            address=gcpu.BASE + gcpu.Register.INPUT,
            words=gcpu.vector_words(data=data, decryption=gcpu.ZERO_DECRYPTION),
        )
        + reply_write(address=gcpu.BASE + gcpu.Register.SOURCE, words=(0, address, 1))
        + reply_write(
            address=gcpu.BASE + gcpu.Register.SLOT_POINTERS,
            words=gcpu.SLOT_POINTER_VALUES,
        )
        + function_replies(status=status)
    )


def clear_input_replies() -> bytes:
    return reply_write(
        address=gcpu.BASE + gcpu.Register.SLOTS, words=(0,) * gcpu.SLOT_WORDS
    )


def clear_replies() -> bytes:
    return (
        reply_write(
            address=gcpu.BASE + gcpu.Register.LENGTH, words=(0,) * gcpu.CLEAR_WORDS
        )
        + clear_input_replies()
    )


def der(*, body: bytes, tag: int) -> bytes:
    size = len(body)
    if size < 0x80:
        return bytes([tag, size]) + body
    count = (size.bit_length() + 7) // 8
    return bytes([tag, 0x80 | count]) + size.to_bytes(count, "big") + body


def fit_image(
    payload: bytes, *, private: int = FIT_D, stock: bytes | None = None
) -> bytes:
    tree = FitTree()
    tree.begin("")
    tree.begin("images")
    for node, data in (("kernel-1", payload), ("archive/kernel-1", stock)):
        if data is None:
            continue
        if node == "archive/kernel-1":
            tree.begin("archive")
        tree.begin("kernel-1")
        tree.prop("description", b"u-boot\0")
        tree.prop("data", data)
        tree.begin("hash-1")
        tree.prop("algo", b"sha256\0")
        tree.prop("value", hashlib.sha256(data).digest())
        tree.end()
        tree.end()
    if stock is not None:
        tree.end()
    tree.end()
    tree.begin("configurations")
    tree.begin("conf-1")
    tree.prop("kernel-1", b"kernel-1\0")
    tree.begin("signature-1")
    tree.prop("algo", b"sha256,rsa2048\0")
    tree.prop("key-name-hint", b"dev\0")
    tree.prop(
        "hashed-nodes",
        b"/\0/configurations/conf-1\0/images/kernel-1\0/images/kernel-1/hash-1\0"
        if stock is None
        else b"/images/archive/kernel-1\0",
    )
    tree.prop("hashed-strings", struct.pack(">II", 0, len(tree.strings)))
    length = FIT_KEY[0].bit_length() // 8
    at = tree.prop("value", bytes(length))
    tree.end()
    tree.end()
    tree.end()
    tree.end()
    image = bytearray(tree.image())
    stream = fit.Fit(image).signed_stream(fit.SIGNATURE)
    image[at : at + length] = pss_sign(stream, private=private)
    return bytes(image)


def fit_stream(image: bytes) -> str:
    return hashlib.sha256(fit.Fit(image).signed_stream(fit.SIGNATURE)).hexdigest()


def function_replies(*, status: int) -> bytes:
    polls = reply_read(
        address=gcpu.BASE + gcpu.Register.INTERRUPT_STATUS, values=(0,)
    ) + reply_read(address=gcpu.BASE + gcpu.Register.INTERRUPT_STATUS, values=(status,))
    read_again = reply_read(
        address=gcpu.BASE + gcpu.Register.INTERRUPT_STATUS, values=(status,)
    )
    if status & gcpu.Interrupt.ERROR:
        tail = (
            b""
            if status & gcpu.Interrupt.FINISHED
            else reply_read(
                address=gcpu.BASE + gcpu.Register.INTERRUPT_STATUS, values=(status,)
            )
        )
    else:
        tail = reply_read(address=gcpu.BASE + gcpu.Register.MONITOR, values=(1,))
    return (
        reply_write(
            address=gcpu.BASE + gcpu.Register.INTERRUPT_CLEAR,
            words=(gcpu.Interrupt.BOTH,),
        )
        + reply_write(
            address=gcpu.BASE + gcpu.Register.INTERRUPT_ENABLE,
            words=(gcpu.Interrupt.BOTH,),
        )
        + reply_write(
            address=gcpu.BASE + gcpu.Register.COMMAND,
            words=(gcpu.DECRYPT_FUNCTION,),
        )
        + reply_write(address=gcpu.BASE + gcpu.Register.PROGRAM_CONTROL, words=(0,))
        + polls
        + read_again
        + tail
        + reply_write(
            address=gcpu.BASE + gcpu.Register.INTERRUPT_CLEAR,
            words=(gcpu.Interrupt.BOTH,),
        )
    )


def home(*, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(name="HOME", value=value)
    monkeypatch.setenv(name="USERPROFILE", value=value)


def integer(*, value: int) -> bytes:
    return der(body=value.to_bytes(value.bit_length() // 8 + 1, "big"), tag=0x02)


def no_real_bootrom() -> bool:
    return False


def no_real_ports() -> dict[str, int | None]:
    return {}


def no_real_usb() -> list[object]:
    return []


def opened_a_browser(**options: str) -> None:
    message = f"a test opened the real browser at {options}"
    raise AssertionError(message)


def pss_sign(stream: bytes, *, private: int = FIT_D) -> bytes:
    length = FIT_KEY[0].bit_length() // 8
    digest = hashlib.sha256(b"\0" * 8 + hashlib.sha256(stream).digest() + FIT_SALT)
    room = length - 34 - len(FIT_SALT)
    data = bytes(room) + b"\x01" + FIT_SALT
    mask = bytearray()
    while len(mask) < len(data):
        mask += hashlib.sha256(
            digest.digest() + (len(mask) // 32).to_bytes(4, "big")
        ).digest()
    masked = bytearray(a ^ b for a, b in zip(data, mask, strict=False))
    masked[0] &= 0x7F
    encoded = bytes(masked) + digest.digest() + b"\xbc"
    return pow(int.from_bytes(encoded, "big"), private, FIT_KEY[0]).to_bytes(
        length, "big"
    )


def real_browser() -> types.SimpleNamespace:
    return types.SimpleNamespace(name="real-browser", open=opened_a_browser)


def reply_payload(*, length: int, room: bytes = usbdl.PAYLOAD_STATUS) -> bytes:
    return (
        bytes([usbdl.BootromCommand.SEND_PAYLOAD])
        + struct.pack(">I", length)
        + room
        + (usbdl.PAYLOAD_STATUS * 2 if room == usbdl.PAYLOAD_STATUS else b"")
    )


def reply_read(*, address: int, values: tuple[int, ...]) -> bytes:
    return (
        bytes([usbdl.BootromCommand.READ_WORDS])
        + struct.pack(">II", address, len(values))
        + usbdl.READ_STATUS
        + struct.pack(f">{len(values)}I", *values)
        + usbdl.READ_STATUS
    )


def reply_write(*, address: int, end: bool = True, words: tuple[int, ...]) -> bytes:
    return (
        bytes([usbdl.BootromCommand.WRITE_WORDS])
        + struct.pack(">II", address, len(words))
        + usbdl.WRITE_STATUS
        + b"".join(struct.pack(">I", word) for word in words)
        + (usbdl.WRITE_STATUS if end else b"")
    )


def sent_payload(*, payload: bytes) -> bytes:
    return (
        bytes([usbdl.BootromCommand.SEND_PAYLOAD])
        + struct.pack(">I", len(payload))
        + payload
    )


def sent_read(*, address: int, count: int) -> bytes:
    return bytes([usbdl.BootromCommand.READ_WORDS]) + struct.pack(">II", address, count)


def sent_write(*, address: int, words: tuple[int, ...]) -> bytes:
    return (
        bytes([usbdl.BootromCommand.WRITE_WORDS])
        + struct.pack(">II", address, len(words))
        + b"".join(struct.pack(">I", word) for word in words)
    )


def shook(*, replies: bytes) -> tuple[usbdl.Bootrom, FakePort]:
    port = FakePort(replies=replies)
    return usbdl.Bootrom(port=port, timeout=0), port
