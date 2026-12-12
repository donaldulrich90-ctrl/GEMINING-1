from django.urls import path, re_path
from django.views.generic import RedirectView

from webcore import views
from webcore import ge_sso_views, ge_service_views, iclock_views, hors_ligne

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="dashboard", permanent=False)),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),

    # Portail GOOD ENGINEERS : connexion unique et API de métriques.
    path("sso/", ge_sso_views.sso_login, name="sso"),
    path("api/service/metrics/", ge_service_views.metrics, name="svc_metrics"),
    path("api/service/plan/", ge_service_views.plan, name="svc_plan"),
    path("api/service/besoins/", ge_service_views.besoins, name="svc_besoins"),
    path("api/service/poste/", ge_service_views.poste, name="svc_poste"),
    path("api/service/soustraitants/", ge_service_views.soustraitants, name="svc_soustraitants"),
    path("api/service/module-state/", ge_service_views.module_state, name="svc_module_state"),
    path("api/service/enterprise/", ge_service_views.create_enterprise, name="svc_create_enterprise"),
    path("api/service/user/", ge_service_views.create_user, name="svc_create_user"),
    path("console/", views.console_view, name="console"),
    path("sw.js", hors_ligne.service_worker, name="sw"),
    path("manifest.webmanifest", hors_ligne.manifest, name="manifest"),
    path("console/sauvegarde/<str:name>", views.console_backup_download, name="console_backup"),
    path("console/dropbox/connecter", views.console_dropbox_connect, name="console_dropbox"),
    path("console/dropbox/retour", views.console_dropbox_return, name="console_dropbox_retour"),
    re_path(r"^iclock/(?P<action>cdata|getrequest|devicecmd|ping|registry|push|querydata)(?:\.aspx)?/?$", iclock_views.iclock, name="iclock"),
    path("assistant/ask/", views.assistant_ask, name="assistant_ask"),
    path("assistant/teach/", views.assistant_teach, name="assistant_teach"),
    path("notifications/", views.notifications_view, name="notifications"),
    path("app/finance/invoice/<str:cid>/", views.invoice_view, name="invoice"),
    path("app/finance/facture-mensuelle/", views.facture_mensuelle_view, name="facture_mensuelle"),
    path("app/ingenierie/rapport/", views.rapport_view, name="rapport"),
    path("app/besoins/file/<int:bid>/<int:idx>/", views.besoins_file_view, name="besoins_file"),
    path("app/branding/logo/", views.tenant_logo_view, name="tenant_logo"),
    path("app/soustraitants/file/<int:cid>/", views.st_file_view, name="st_file"),
    path("app/<slug:slug>/", views.tab_view, name="tab"),
    path("app/dashboard/", views.dashboard_view, name="dashboard"),
]
