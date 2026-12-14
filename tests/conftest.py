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
    "c-rlnbx>SQwBYZ+V1o_rFt}?75(q960>KF$5<IwjGPrAS_h7*_!6CQ>2~HrmBmsg;SSH{1ws!y7+S*s|kF9#AW`5msPWQRpG"
    "u?gf>1it$Czk;f0003<LHV1a0|Y=P7zBXt^KU8o(2y1_&c6kKM2>$_@qa&qiT+8|ss2f4SpP{w{w)VaAPcZH@ZRPk-8X=MUK"
    "Cd=bC{ExwW$s4m9v9~J<P(v6ZYE8&d~+t;BM{=Lz-=0dV9gl94sLqAnMQC77o<^-2>9{f9vIc^<V<4{agP(y#L?$xUZk`*eD"
    "6~KU<&z0GOU2;O0&git^X#Q<CLqpp246fgLL4%TEueY|k@v@qd3JONr<S1sk$*iiF(-JfM#}_?h+5(d6r*KPi|M><o4TYq&p"
    "KkiesOW)Nf)CBXW2<IuBxVMY+d_G~`hy$hyV`ip7YHllJ)I^Y6#pMzuE^QxD-Drn)L+9Sv)p2SFj|8C&PN?uWQd`yjD6G8zk"
    "7b1}tBc-INiwAeM36k+Y?A()C($MT`2fVHjWu~dcXl4r)9RshML{q2n9kqNM1}bq#_XiGY$U_yAqiBmCh6v1UI8aV|AF6S!O"
    "h5N)V2a0r8KSB1CiFJd2vQgmqtbqj6-tati!YI>m&(oYh)?a)#WsLVwWBnjx-IH`8VXq{a()(V_;400L#p-WHJuBosS0(PCi"
    "#Gf@3%0R1Yb4HxRy^$8ZQW^1Ba0WL-mbxYhuKKc>UGro32aP7{}bh?B_x*Bpx_}e6QS6-5hmANH153eH5^`drrD^b$;-2)ae"
    "USVHY>sTxmcr-a{@c9T$qD(A0~s1@J>$!!T9A^v9V*Op*k@SxRi%mnY1mS@mWO)gY!RIFl#(??XLaB-Ve*`dn>ZM`Zr)5e;`"
    "PwfRf%d6(IK6d*RH-Op7Rzg@MIMe;0{vS52G{L2>P*H&h&I(0;~;<B#(?8p%ayKuvznew6_TMrx8zVVDLG)c0DF};qOkaq^b"
    "=2nnR)9T|%rCC|#sJKreJfjoZ9M~*_eoiK67IT%ltwgqox>@HDa0qqO`(2hn)Qom@(JA9PI1AfL(RIE}l9OiUL>Z%rMAx;Sj"
    "1Pv_8jJ5167T4CiJf4uWBYd&oxGnBQYPub=}x2PdbEhzL{am&ldo}KBg+?kgj+Lb--4sekcf&OOyw)8eZr2Zk2~SjYj8_n-%"
    "aciz*BHq@T?iZ(R;}85phYz=S(!@an^aVR-YCZXdp5%{RP)e?RuY|PW$O$k`kUK1jR=ACnP({Cn}XIKD|GLjJESjYEu97!q*"
    "*{OBKF-dXfPx&G%LF-VMw^uD@cyoV(eWboa@H$_kYb>dylH@Mb5uECm%fWt|3gWo%Q>y#FsEC0vT6JX8rgzBT(#tSfQtk4az"
    "E_dV)*oXQ&)4FyM(n<=*(ze%-|Dj0sgh2bhWRBuO6qZLg$74)3TH2_VxCFTK69v}LdJbe(4O84UViqEgM|97+)@}vxJI(v!J"
    "#`dotd5YtO_N+OIP~(MmeEW5Nefy^4n|;&b5BE>Y_8#}|zuDV6q;&k_!B!|^)S_<Q)}8u~dsBzy-A%RZhVy^csnf;c@}KP6o"
    "<CUe{c8>$*Vj2Y(6e#XEck&M>ma(gOT93@V>i<arr}1?&fUTpyNTxMxG|FI%?hamUw+{ar5bH-e)>|iOTJW+R9&1^VL#7q%%"
    "ubg5G5((3^0WVFUhzzR$6rFe3f_SE>bAlrkkyLQ;aQ*=#Mv}5Kxcj0cCbdzo^nMtQiza)y~P1RIWzL2xk0XOy&6ES)XLw)bO"
    "6LIZC?H`jxSL4b3>~yQUUrMX-JM7i+s%QbBg;&V)aal~{X2jB{Cry2tN2>i5<CnHw+qztkyK@|9X(w^a$JDByhD(-errh+^#"
    "2(O8-x%=8b6XnA5dNu*%XeP&gnBAR*hiW_|oif&?@#@cEX9G=?2*8R2roKkLNm7w8%DuP4%E_j;8lY>841yQUTVDExkGONtW"
    "f=tZOKbH+-+rP^R01f58jeiPDoN%v}lx`>S_>2dSO>Kzu090P*&E|`}><jCD#xtupom<#VX0-CD4^P@D!~-;`7U8it=+x5v("
    "x8Us=d|m&&dF%J;69d5#pCuz67=TGP_Lk?wKx+Ry}-z`rro=w^e|aL!_8|~nE3PPhHkixPPA7{duTqO`(@UEVB8EBotu(Ok9"
    "tZzG06}+d%n4Yy#3jH@vf%`^9#c$g)l4q%nYk&&Q32eu49XxxHLIK8PU@;sAKj}lFb7bu~!Z~S@p{6s=R#pGDqk?dWHn|<t%"
    "t(E%s@YDEXQ9LwZRQ!oe+3c#Vx#0n!xREVKw5b&~*(W+B{H)4LBnnZQ{<>vxn_mXZntU9bH9T-XOy7x*ipK3bMG$!{ufu4}5"
    "I7((ZFd;Mnvn)2pGe$&ZeRoH!YC4QqLy8$CI0XJ`fG<^UY1p@b%7oOUybEu^xihhs=iFutu`SCkVuB#_0r)93WpY&w=oc<Ik"
    "Vj^3`IE~_cyLvJqT*l;)w$bR*-qynW7p{F~3SE;8;Z}}}wz|YJmB&S<%u+}3p%5nSlV{t3xM5LKJdS8#?mwl)2IqT-UTq?DP"
    "ZRPnj0EQ+Da>!`tNhDrGVxII@i5h$g{(_0qG|>GRwq{FP!r-D(0_MRE4}NgGm9wNd{<+lmR8JNn!##f+DTCo{8Gb9)Z+_{;*"
    "0he&huVuPGTa6$!lTTh}1-zKd&F@!CYdv_gdyiaNY1k!3A;&iCF>FZ3D7Yova$KgkwBs8eFx029EJ?8!F|DMR8KcH6-a0@x?"
    "10KGfUgE-Leg8$Jl}VT$16*BhdmS7i`S=oF)UFZONeyN0QwUf|dBReoAEdSJ$w=H)BW0%Jl9mSPm!!qt4Z<KR*nu6$VQ5Tle"
    "Z6UUa6icKKzN8idH4dEn)G&#-(32wU(4K;PthaO`UfMOs>$JQG!(IZfMLuXWTHHuD_uadnWCRxH(9r~2l@gi5qyRO``6PFB&"
    "J@^E`yKkWjV|v0<rd4jt`lR71eyvb5=tn@X^sqnONyDE<H;r<XSJr&m2M>!NrL5;Mh8iX0`EG4imp|!7ymOqQBu7Zetn|nDu"
    "K_C&oE`Q*Gd+mwEnRH=rBlUQu-Uprf`5>_sHpH)d8GTekQGA>54E1;ivCvP$dkU(&+N|!JO4d*7+=%WdFKe}Qi2ICD~@+{qG"
    "zCMgKxkFhr@bmsrmLGPm?+|dw6|aRTP(+Ei0zylQdZ)!9q81q8GHrUp6Rt{X<Gxlp>Loagc6i9UJ=AYO;gupI%4?=tsXn6#c"
    "nuM}uBmIWAz;MR$0h@#PD@KLH;Zeq@|g9%;03;=B8YCHt3&(u{{6dQ=odYHIv4))EFqzvG7Ip6sYeC(d9n65mLJn{j`R$MNk"
    "Coge7z66yspH5m;$7w<~1SCo*jl{asqpRI*t3|%JSSkNgiHYCpP*!HXzoM2w3_wcf=Qfj@@_=bll2(q`t8K)HunhYSS){S4q"
    "2>WajK@{xrZVU{3qj9244L68`M}O!JQrwWzt2Uiv;7(}TW)bCj6=Kx99wP`hBu@N7)gzG??JWOLhc7a_O<@){8uoNEiAUIzA"
    "oGO7N9lVJm720pazOkfMbUnvcMkwjaw#pN1oWN98%ugT#RI-re^Kf(IXTe8+<!im3DJg}fBHqYSWNOWUB4UMmJ}<HoI<Pv@k"
    "RfsRn8sBjLn6N+H$$c7%$y=fhzmUVsFBPRjwW^7p3A#B@k}eb`4H6_WHZrr2diovGIHc9KG&3;k`|g5l$WEsay<h$HeNH{vN"
    "|VgY^|gr56^3nu4(#reYB4h=K0ZDD5bQ<}6os&=-1<m^Fmj@`(0l>uc`Vn1cz0lEPqxoe%DKAz7DYPn_9`IiMb-6m{<L1G?s"
    "<d)<Not4yntdEpV1pZ1{yu<*2o0V$FRQ|^bF8`+w!4Hu89yMikQk5OW)M{|v=xVT6!iBGXcGK`7Tg$P}bDGPZ!X_75xEQ<6|"
    "dB=F75{_n8r}d^T)dbZE1Hlw(QV&bp`TG&{uT?%iGY{RKI!C#Pvkb)Djj$}jhBkD~4@&iz<CL8EKa6MT+#3mKr&^%1gf~-uV"
    "@oD1dt2%!9?a#PELj)AD9cWOQ!w!n)DvFJY<+Yg^j)yfC#MILz4oxC5d?FU=^gJLP8xbt|Aj?%;$<v&n5y#{HMW5gU%qZ#!$"
    "Np@^0dN<UF%#g#GV`&SPwe~$U}7S13faIRu?i4$1-rDJ!;KY;u&VB7Fv#YqtNB(OhBNw4f<nFnfLkT>ho#{n(e{}I;3*$J&a"
    "?8WOyuw91VtXp}{`?5n)A)9=h80bPWbs`|(T>@<+xMH*@eP4^bqcg>MTzg*v|syp&fX4BAp00N5U2l%7<BmPflsp_w=_rJFf"
    "QG8-e9_V1oAnhKUv6bJBc$)Nv9g-O<Tzt*bI6}L8c^W#l`n%xqse0y}GHN8Dx0hKXeIJXF|Cv_1oqEA@KoJ(f?@Rh}vB9O^%"
    "{uiU<J}F7Lr4C(kugY0)i!z?#FI7o9JwJ|J`U)u?)U^0%NMky%HSHd*Ix?vt^UgG$JB}2jp448gEua_m1Bh!mQ_iRUib^jj`"
    "2*T=bN8Q-`^P1Zmd*0(PCO@-DVaHWyO3phe)QLavfCehnv2IS(@nq5i{*6kItQyNOxbctk$Elnx6U^f3D5+>BQ9JbU8f4a$l"
    "O7-(<g?L0)*A%1CpA{^qzB2<l<2tcx5Pnq?EqFr$yn;a$nKgn)Tla>GEr7P~rC9-&=slbdo8v3l$IM{L$dRmgCtY(v7I2Y#1"
    "5FAjHR|7bjcWB|b|yTtck$gm(~4@$Nw)aYUlrq&+TCG+Ha;$yvI&s7mVjyYne24a;S08=Rk>m#Sa*^yUvf|JVx{n{|rQw}J@"
    "B7lh>{>xU<;m;if(l)G#MtgLw$9}2s|M`>)t*vcXc%DTT)J?FAyb#N$-Rn!{1wtBhsb$^eAhwxjb)YdL$KR;m=1*yDs9uG-<"
    "iu!kpxRLlAoaW+OS`f>uOU5VbGWz{$IsSpo9_eH@u`|T3p~w|CT5M5P80J>JVeusYPzy10L+6S&Ro>o*wt;S$sf_uJ)n%@TX"
    ";XI-Zk$2w5jjY{EN!wW`vF#QtLR#g<86MT5!~0CmLeQ3)x9Jb=5J0w#qQJ1IyMbiIX?4batA$<T}ajpV0MoxHoM|9QME~j2q"
    "oZ@ST8A2?L0fpW(=q-tl08?y|DYcb{1~-F2})b8;67>iMA~+Zs>4!LmQOSi6a<W@rYj%i(lAe!lq%dMm`V!F=$<a-NC9uX<#"
    "ZE7fZ)j#jN~`OymPz<%MVpv?S5K$PKaj?G!Q8OGu+#(z^q{JUX@`Ph14bxY~=!`H{#XwXEfpZr2%+4C8Ewx%BmxD<?|9kKfm"
    "L1gADto5e<p8E4?8xjC<p;O%KMUesH1NJ{5(YSm}`dNR7qPhs#K{lx+%JOA$^jWAeyrt^{ER<`Y<*&^y4?PdM3I@>nu69+MY"
    "Oi}`HrfA6{OgJg-K9^wmc1S!Z<}pi&n~|(r<7HTq73ixsAgS$zHiodUF72`y4siRx&3`1Qm?Svzxq3g1%sSVpaC>VxcwDtV)"
    "jHtjLPE-vTS(WE>&V$1FIVeiDG!4Q5v?(1G!sVc@#K*Ifi3HTPlCJUgU+79@8O?p_o`!(7t0<jljTELG3%fDTGqXlC4;@3F="
    ";L^{rz)JhwztFG#{n+ZUE0|ckNafPg8<}d=KI69ve(GUE+@~{V&Q1EkvdvdusT=%byXwnssQJZsqd{vUWLv!@P~P7+$1dIoc"
    "*`{%JT>>eDWOu<1+r&f6XJ4i7Szif3nT<+y;r&K`xRZC1da-!u}yX)g^{)9SF&8s~Nxtb2c3n_2gDv@<4$_qSF%vf*H=S{-c"
    "MuP0M}oyTu#TOrY}tQYz2L`M)^IOKK%J)~Nm(U`l`HmN?{H8Rxxk%jaJ>a};Xpe|05bX4F=*^K?t%mWT>j^FYC5aE$fspGaw"
    "$PSpqm-oUF|A5N>*~S6ra7lnddMuz21cU&1HWmP^4!H$(2gm?YD5wA!3`WC5$H9PN5@V4=sIg%<Ot@@#T=;xYK>`s%aUv;VI"
    "TARjGMO5=7KJXQA(aWW8I2XKEuACGmEM!Vml44f#2m&F#Tv(!$ezlP$(hSl$X&uy!CTE&&)+Q2`k+&=_u+uhi138SwCLQUC9"
    "zfUjmJ9@2a<<UC(;)(H?jao4lIwUfTIY76F(tWqJ9cfW>R5$#-+-4f7=t$5Z9E_lGBFkC_h)z)zZ_|H#9IYG&8a?wteAf;`-"
    "9_m9HtnEXX{}BFZw(D$zRib*4?OZJ}L>eT74{W4%+ebE`|IYp>gY`-sPc=d{<H_ma=5?}p#bn}fH9h!g*dfSW)7B?ugh8G;i"
    "E4I>UGkD!i(MKMLQ#c;*)#R<lXB#6J0N|Z~2Co89@rD~<=rW<CMWSV7JW!vUB=DOy2=KB^P3WJKmilg4gl_Zv?mSvXbRuq0H"
    "sjR4~uCA|Xu5GRBtnY0YXdG#}k84}zJ}!M)ZQW?wX+P*V>^$kZ=)UOzP<z3jG5c`(p##K&<U`cMuo0$FwlS`8z6rrEB9r1%Q"
    "qyuX@UP0VYI9oix(kMjCQD|^Rx7sO99Lb}Jiq&{BQ}CI!?vQf<8~5vQ};6Wa}NrCl>DstRee~0)O_6fyYr;?bl_~{eBxsIa_"
    "(yBdi7@GcIVH*-5~%%1%Lqb62jaL$NUr~J9Gvp7>bGF=Pwg?h>Dt9z^quVz!J@qrBB)DTEAd533VB2ic!VupnfardwH>UF?c"
    "k*p5lacJi4CI!`c7h*$bX_@i#85#~0>?`M&EHTZh9nDeEb*yfNRXJH*}7qGDw;3K$6rKp8w<U3iD?ok13s`A%hMtp*@6)PD!"
    "79XXK51pd2e`|p4Sfq;wqW}@8umyK0S;0Fo-aN+?2C?MWD0K^9Xr~n(@017_`=)N5!$jxH`0P6u7092z0qJtVx?;e6MU9IiC"
    "cw9YQg#hR$5daVcKf)Bl5r;k|mLQj;mV!w$$*{?C$??exDu^hG!=;|cDZ!sAE32t!J=0Y+R5MXG)3DOC)pFE!)$x4ptBcSJ("
    "hoC;GK@1yG){eyX_EW0@KuRvg;}+Ey+yNSt5v6U@9P1Z5!(s7Y5O^cCC62#4d)$~1J^^h6ZZ>`8&3e_1@^}D!SRLq5x*gSOO"
    "1f}GX<~(as}}P3x<e<iib&s%SFH=m7~<6wPJK*4dYDW%@VBM*(N$Bxh8w2_@*M#g3`k>qB7&M60=itGIMkD3iC?}DhjKM>Wi"
    "D-x0ZC4_LdElk5o*2n68|wTB=^H*{I#AJE%WwIBC3Sx@iVbTEHJMKjE}O+lbrAJE%KhT}<6<JzTwfp9T9w`o#yN2IYp}!^$I"
    "SqgrFS<AxI^U(6=0rfjDjXI#H}&ic+F=7Sc(7NeHpmJ?S}zh$oGt`&YSS+Cfr-mKqh-frFL-0j^P*dIBV_%Z!+?$^@c>e0sW"
    "&hLYh!_$+qi}RZc0QC}lg?Wv01HC2w^UuaV5P(<0Frdmo6OdB4D}xDxVuEBkpJ775^spPshPN}O&&SWugSgyJttC4rG<0&#u"
    "pzcuKjtZ#uIhPBOiIgDuR*~=wP&s`<W}?b$H(et-uwBZP#O7r#Ak4g|6qBI9zgnGAv4Qqh2i^0FiVp)3kM>?HyPDeV_0Qa_e"
    "UYhA??Pp==9Z?6OD?llQ?E6y9BlJ8h}H&KG9!z#}!Jg`x%Gok>qcg%VTCP`xzSpM5oO2>@8H!N54(S0;S*K1J<0u|E%IU<jX"
    "{W79Bu-KNJ49*>QK@Q)&PO24X^CL*)YVp$VdkV2EQ%VaY+@*vdF+xLSC+_=Zpu0y9D@B3oid5?4}BGGB58MG$2eRTOm`O(Jb"
    "7T_!A-zL24Wv4W|Zxt^t&wUw=ty_aKvbA)SxdzxpCcZqM6e?wsB!GYl6!xNzk;TsVE{9iQQKM|XESoB!-TMb)}zn-$0wOzFP"
    "X20&R?YQss%lWs<x$CvtojWRt2ZkrM7rr-<51B8OAKe?qx2y<Gf8Kxxfx<yz!IB}ep^9No!&M_RBcDeZM8AkJjkS!kiFZhFd"
    "FPSnlk_$@FeNlKGA%a!T}Db~MpjOCLC*W!^1Q12x`L*{PemQYJ@5NVhD*oGrpjk47C(HeT(8=$-mm#p`@8PE{<`6=5tXzFqZ"
    "zve|0B^SvR0}#x^~76)=thY-tGrI!o6ajCHrLi74KISVU))Mp!=2N?iU>Z)S?3b?fp+@|I*H!+rfhSCAWpOtvR==)k{}yYZq"
    "=?2YX9y0e(IZ0EYko^53a1fH?Nx{les*Swg>~!FF&!Q-kq@5|thk6ad4l2_~Tnf#epkkVpW;j&Jts^huzVDGkc1-^nD3BQBp"
    "TF}M*_g{hixPbM7(AIMb_wuKp8gmG-KIz>*)&uJ9%u3^uI8!~$ne2Poy<(4Q<+<kf><IeCr+_;x#gBe+<mElc*z*}G6GYrH4"
    "UN!o^>+{2hK!p7&*#qbRwp$Lq`+IGVkFK%hTe2v(kCifdA|y1G*ozY1)ZGUyymxnvc8m9~Gr{q?rv^$CFF`&a8<1EqLFsr@p"
    "RI+K69s=;QJB7uI&}PPfR(qvt9cdZ6XO68d&1r_MQD*8m>@zHnnebVx4y&3KlXt!_+jMNxWLMM1Jyo0#LRmXIFZJWnRXGN=E"
    "aQ}|MfYPQW7n1j}<7Q!H{VI=ej5Y0uRBt0+Ikj4QlR@5Kz|m;P8p$rSvUIP95hVzZXi5GvgusDJX}Z>aesKQ1!+-%uU8$73~"
    "0Mr{1d0w}oyjKd}E<>g_REA;vbA_4|8__4$v)Z|-n9Da!-Em7~LH(r!K18)tjul?V%74?8b8p7kl&*hQOT*)NSL37tfj((M%"
    "ul@CS9qEDHfKE$Nxl#kY_T$xi%_X}Bu+A058NL*~7ce8n5@wNE7cB-*<n0_W?JQkwz7BXxPd14IdSAmq%`dgDq6GwLb4w0HN"
    "hU)&ohkN6ToZ;z;Za?+7RcpH(qkhAJ-f^sNv$g0;f9dyaE0URym=#5gmw|6;Mb>0f7_4w5V`9n**13dLx&AgTA>DA>k}_sN-"
    "_Tx>G%jqIi=Dl=_S7B^<@`~Cz3J0D_91k5+N*geDm1d!qq)x}w0z-(BIm7Zy_%%r{(*D7GOc3yl4CvmR>5Y(zMjKAFv(a*x8"
    "&5OdaMe4_{6$;C<Z-p!?L>14!wL&K*xIJgPL;RUaM(^^5SRRB*`d}-7eke+eqzA<C00gGPUL4y%EC_<<{V`R{awAaGhE-9k%"
    "xA^TJ7cdB~=A;h2j2(6naZ5SM&JuX<r0wtU&bEtuo>S+3eQ@ZN!Pu5vrLY)L5>o&|nA0?*};_?~FIjMcCZHgy>(l9nB&IUgz"
    "#Zx}Y!94MlV8^k_ZjP+SEb!<Oyu)YOD^U{ki{td>|oEx8Zwk-RyNTQmb?CywAqOzfEX{%r&JkpXa`bCJwDSzB#dq|KoIehz#"
    "zu9XtxVgQ*+^dI$N5%BoK6>OulEN~#kb=5$J^|5mb&BS@%emHV#<Q6B{i3uhmDyP<p01)N8+<!mMm7$XlO==8CQ>d2vMj+5n"
    "*>A!E$q$gEvA=-s-;*)6@Sn9(tX{c+P)Er+3j~6;t7#G=F4;nT+_NODxQBT@08-bQj>n>Qo8v~<4ILf%;TpYS{t7T+Xe2;Z;"
    "jMOhnr>`cMBDsR*ha5W$YQeT+pK*dcM}8omZ;)GEJR6Ty@P;<z+(~xHt!#{|20G1Xkfe8Kyybf{W6B1L8dM-TmQPvYGko=Jd"
    "hs7N^feJoQcAt>5Xj)ZulvK>M#xySlHfLyAJaKYzXLR%EfTtn}fgVjA9|WOq<D&7m5cY_DZiA`$Fvp=rg!6RcybVO2O&Fww^"
    "g`EaFXVf|}V4R7dRDQ86a$6&=s)(CuL(6%*Wq-->OU@~V&EhqfoAay|bO?bsp@&Mc@+;${!fFqkJ+4#w;lF#wIWB5--PGWn9"
    "e!`<RqI>&B;T3!GCe}JkHacQ>JxWb4bT{j<ISuV!n)kfc`L0s1H$NN@aqd!<^+LL6pQFT?IvUcXsWyK?k(4@G=-sRw;W0ctw"
    "h$?!bgl~D6i*|r%!sQ!BGmZK0-Bj(%=Od*PveCmCXJwKqSumAYwZ|p8NUE#cf4nh+q=S>9*X>MMQ1hYTTSdC%XFL#csF_ldG"
    "`H%=k#x)R8Jbq1t%=!k2L=5@9Fv0j!{{t+&h_8(3Ku9Qm`FK=q+5LDSfPzV(%wnTN6TI&XCAuvOtADHUz>wuwXy9=n#e1C~?"
    "kz-Z?J6vu%CXJF57&O|i8?Q7lvOW2B<!r(c-oKL)l?$-`-YntlfchsEA3TE@Lva{kbsux4z9dc9kD;tn$PaSwu{E4BqE9){%"
    "=h9PTi2E#Fi+O>3eYrWd|mR{Jod0tj*uqzGe(9v_uCL{U``{3RYl+!~<?<bClvG2t2bM@RzNq@&>@cowpUn*2pjg@HSdgHEp"
    "@@08~)slCI$iJ|J0EP)VEv>1c>f$UEMFtE^jca#A($a6#Ol0thQ`v&*N$24HUrf55bRp4wk8mX7@8SRMKM-(_&VMl=r!n#R<"
    "FO;E>B#h%|Ife`j0$*%5bA_PwcqMB;vDpgDhQ{18+9Bb8{d|0PGZ8Z6RE8d4kG@mZM@g+NUS2Yv#8@d*+Y*z%@Sr4|0AN%rU"
    "sH*hNKadau{l5cT8HPcT9<Ul2}FdK0hNc<VW#umax6Wus^TfkzWv`Pwo^vbgN>&7mB^IKm&bim5C?O4a^2MPtAIOdY~34dA2"
    "BZG>HCs_@UaPGJo%hVt;3f=&63o%$tYn({>cB#)BeukNTdd@;_4zadIZWnF>9{em8EM`sinOFE3fKT@&AKS@7-`E@k^y>Q~1"
    "R39+ry^bPsFE+j?KrEI%m^1FKMN|g%ISHzHn9M!mwt^vKKM1{DlL`+#Ju*VhP!DS|eZw&m$r(x>v6{0S<Uez-bFw%sQKV}Oi"
    "Z=voT?9XVB3!a%&n(UUD=U}fO<qQrE&M$13taX3L!uqFgK&G~v@W@-pxUz5f{n2;JR#ysM@xI}ZqkMx;)hraB#Ftu{hpoTar"
    "&pzawJtsiw>B_V>3`}29r|i$lcK0UB{HesQ_EN$OQm-?JW#eMuhYs=yC4{!lpR))EpE2?>fJ$)Equ#`UavpM>;^BvjuT#N1D"
    "h{EnA!iyyPCvLiuEgb)azT~xgy(8L(Ad!TkUaV=+KOqM$SU~aozim6^x%5X-aW_QL|@l!XHyB4jGB4eQWnWo{1(xJs8C1Bje"
    "uj_2k^SP?mnbj`iqfYpk)kVE>2sYcYGBv6RI1^$k}m=Fshdd2;8IB*br9F!gi24ApOas+dAX64h&8{6|9?{G-QkY-x>6)+<r"
    "c9f&3_A`rz>sDi$fx%0I^bPVTcpx{(<#gK32&_(2stIyEk>mghHp`9l~;-W*%o&lGRgoq<AK)D~q<N_C{;|9o$<Wm)8$%Un7"
    "Q+^&Fxwx@CCL2Fm5HY?&|B#g2P|i=_x5#kp7G9zWlk@!pTbRU%kKxM4*o+u3XU>cD82CmjvwRHwuFYI;oe-A|mr*SaGL!@Pk"
    "$V7_6{sca)KWK%Qj6b#$y4-+0wKgwMVH@`z~4^jv-Ft)BH5;nR6VOFeqE3E16&${$KP}L-WaY;6+!4|H7{&a)h~8@ySHBwN&"
    "HM+z0~pXW$v2V#iW&xKeVL?P*jA9<A28&=kY=KErGUpF?5@#Oj=(f?9xHSsEElD0w(a1W!3U(+E+p~80O6#qsa{jfs4k63c`"
    "qh@lj*dgE|QaM4o{&&{k71saXSXJxQg|(N3O2IwR(jbF?u{**m!~g|IsL2^|fQg~+i)o+ZU{A}UbW{t0Iw*r!mSINModHGS_"
    ";oWGCU^tbYZ_@~S^!TNbR1ID>zJ6`pFtn-iPF6E+Tpr$x4X5DVh`TKNTsQVi{v@SX{%>XmN6ln4#T&Q_6x0Vq1=84QS4OW{D"
    "cw`<5eIeax;3g^Ma|V1`0!{K`gmqKpp1<~O$v9f$?(?W4%W2d1HL~NB@Gibk6V>qve0$rw{n<7{VA}R^QpuD-#ai;1x5`sf_"
    "R-`qS`;G|j$O|ZxtDp9K7j*EXbeYZp{;s!lg2&+m3`t&kAKCLRLFWejivU8F#cJIYO;B-U^hCammY6ysh|~XuHX<u;6kC$yH"
    "0i#VkCEMNAPKwVe&^rSS?3>Q*lts)dIalK@iAVidKF24@vInoy^tS0E5pz5P3QmKVOWum3`DhTZwYpI-Uvd*V)E>o^|%r&D~"
    "?K(4dsayx^Hbuz-u(8-b(w!PZTdshG48Jl?dEa<hE<gxv<X`Pd3`J8e=E2UXIUp%(fBJ(Z*C?LXKPZ+ZUU&t2U$mCQ7emCQg"
    "e@P+iaNsqwxvzuz=*FCg-4KyjXU$2$vzrI*~LA|&(!0-we-#{!aT4##(jOM*NR#UL<=K~DrBdt}@pSi!e?4kH|7#Cz@+9mX0"
    "%m7;rg(pg;o!Se|d|-0f!#mtAoMAdWh6U!M8RHq<hzsI*lxu$koDq9kyde>tSvu78ODbK%iRVZZF*YPkxm56hW1(D&Q>8{N1"
    "d5RSH;DgC@K4(F?;*VR|BN9ik{`qX`hy_mTpN-1LyARlZ*qwh(1<HABNC!yaM@618;ri4`+dtkzqRwa7V`)E0B3+OX@Wn3Ii"
    "K*6LXDJ`Og~$4sL~Gk=kID*GzGep9C@b1*s{#7QLpq$f@0LUAb$(zAq(pwwbFmJ7)b5sT%?v5>4G!>=|bSI3nrwk2<azM3Rw"
    "f|Zw=sHOW6fSgo5Q!Ml&qWR$9F<k-$I#9SO91JaJ5j9Slae?)2f#(fyxXMKEh1uO*1IJyk&3y8hb8{x<Ay-?aYr?FrJB_t!@"
    "Bx1JXY@?sz)03--}99G0}@6n2b%puW=jm#m@3PB>gP1u1p_#P`k_sB-V7ztV=RsxYaB#e=uMPelYsYAjzpbaA)&ctw;>Zp9s"
    "=JlHm2^J)nkYGRph6F7V)JRYwL5>6|62wRlA~CX(A&lR3k6)el7)PQCiC82YkWhW~Yc%8eeXl?P{UwB}%RQj)mh-sxk0)U_A"
    "g4nw4V1Q_WAlJna?xjp42@*-5}iMxTNs3GN#WEN^utWXjLw;zvbGLpeuy^N0erI)j`a*IW5#2VE|*QdkspX}j`4J`o-Ps$i?"
    "{U)Dvh9Qg$<GL&^hD5E8tUP936a5yDx>JRbj(9Aat&6;L0_ly4pM+XPNasPKzQL^Y7VFyT9i~P0RrrR3HG2h$>gq^gdcn9k<"
    "0!IPI=axV?1nJ6l{nV7E&^k(Cr<@GV-Sdwj#iZnV)6Hr3>oF1OD9=v*)FgMq2ipvcy!3;~<bZ;WSky>cEVBp87Gx?ld&nTKn"
    "m!Q~K)<FVd7EZ)DDgQ-0P0Vu(k(1{{`0DzJpI<6AM3B(MFCEvf@IK3V1-+jT;F6nvk2NlTtx1DJJBmnlmXJY?b{#*WA{#*Wk"
    "kpBTmNt8b"
)
SQUASHFS_REFERENCE = zlib.decompress(base64.b85decode(SQUASHFS_PACKED))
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
