"""Point d'entrée des pointeuses biométriques ZKTeco (protocole ADMS / PUSH « iclock »).

Ces URL sont appelées par les boîtiers, pas par un navigateur : pas de session,
pas de CSRF. La pointeuse est identifiée par son numéro de série (SN), qui doit
avoir été déclaré par une entreprise (page Pointage). Les gabarits d'empreinte
ne sont jamais acceptés ni stockés.
"""
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt

from core import pointage


def _txt(body, status=200):
    return HttpResponse(body, content_type="text/plain; charset=utf-8", status=status)


def _ip(request):
    fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
    return (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR", ""))[:64]


def _options(sn):
    return "\n".join([
        f"GET OPTION FROM: {sn}",
        "ATTLOGStamp=None",
        "OPERLOGStamp=9999",
        "ATTPHOTOStamp=None",
        "ErrorDelay=60",
        "Delay=30",
        "TransTimes=00:00;14:05",
        "TransInterval=1",
        "TransFlag=TransData AttLog\tOpLog",
        "TimeZone=0",
        "Realtime=1",
        "Encrypt=None",
    ]) + "\n"


@csrf_exempt
def iclock(request, action):
    sn = (request.GET.get("SN") or "").strip().upper()
    if not pointage.valid_sn(sn):
        return _txt("ERROR: SN", 400)
    ip = _ip(request)
    tid = pointage.device_tenant(sn)

    if action == "cdata":
        if request.method == "GET":
            if tid:
                pointage.touch_device(sn, ip)
            else:
                pointage.hold_unknown(sn, ip)
            return _txt(_options(sn))
        table = (request.GET.get("table") or "").upper()
        try:
            body = request.body.decode("utf-8", errors="replace")
        except Exception:
            body = ""
        if table == "ATTLOG":
            n_lines = len(pointage.parse_attlog(body))
            if tid:
                pointage.ingest_attlog(tid, sn, body)
                pointage.touch_device(sn, ip, n_lines)
            else:
                pointage.hold_unknown(sn, ip, body)
            return _txt(f"OK: {n_lines}")
        if table == "OPERLOG" and tid:
            pointage.ingest_operlog(tid, sn, body)   # noms seulement ; lignes « FP » ignorées
        if tid:
            pointage.touch_device(sn, ip)
        else:
            pointage.hold_unknown(sn, ip)
        return _txt("OK")

    if tid:
        pointage.touch_device(sn, ip)
    else:
        pointage.hold_unknown(sn, ip)
    return _txt("OK")
