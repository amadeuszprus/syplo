from django.contrib.auth.views import LogoutView
from django.urls import path, re_path

from tracker import access, api, preferences, views

urlpatterns = [
    path("start/", access.bootstrap, name="bootstrap"),
    path("login/verify/", access.verify, name="verify"),
    path("login/", access.sign_in, name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    re_path(
        r"^settings/(?P<tab>account|project|notifications|team)/$",
        preferences.settings,
        name="settings",
    ),
    path("", views.home, name="home"),
    path("projects/", views.create, name="create"),
    path("projects/<int:pk>/setup/", views.setup, name="setup"),
    path("projects/<int:pk>/", views.issues, name="issues"),
    path("issues/<int:pk>/", views.detail, name="detail"),
    path("issues/<int:pk>/toggle/", views.toggle, name="toggle"),
    re_path(r"^api/(?P<pk>[0-9]{1,18})/envelope/$", api.envelope),
    re_path(r"^api/(?P<pk>[0-9]{1,18})/(?P<action>deploys|maps)/$", api.ci),
]
