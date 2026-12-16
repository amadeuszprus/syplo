from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path, re_path

from tracker import api, views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("", views.home, name="home"),
    path("projects/", views.create, name="create"),
    path("projects/<int:pk>/setup/", views.setup, name="setup"),
    path("projects/<int:pk>/", views.issues, name="issues"),
    path("issues/<int:pk>/", views.detail, name="detail"),
    path("issues/<int:pk>/toggle/", views.toggle, name="toggle"),
    re_path(r"^api/(?P<pk>[0-9]{1,18})/envelope/$", api.envelope),
    re_path(r"^api/(?P<pk>[0-9]{1,18})/(?P<action>deploys|maps)/$", api.ci),
]
