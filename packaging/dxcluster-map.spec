Name:           dxcluster-map
Version:        2.7.1
Release:        1%{?dist}
Summary:        Interactive map of amateur radio spots

License:        MIT
URL:            https://github.com/IZ0FIU/DXClusterMap
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/%{name}-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  desktop-file-utils
BuildRequires:  libappstream-glib
BuildRequires:  python3

Requires:       python3-pyside6
Requires:       python3-requests
Requires:       python3-sgp4

%description
DX Cluster Map shows amateur radio spots on an interactive map with grayline,
heatmap and distance/route from your station. It gathers spots from multiple
sources (Spothole, DX Cluster via telnet, WSJT-X via UDP, PSK Reporter and
SOTA/POTA/WWFF activations), tracks amateur satellites and passes, highlights
worked-before/new DXCC/new band from an ADIF log, and provides sound, voice
and push alerts. The user interface is in Italian.

%prep
%autosetup

%build
python3 -m compileall -q -f -j0 .

%install
appdir=%{buildroot}%{_datadir}/%{name}
mkdir -p "$appdir/providers"
install -m0644 ./*.py "$appdir/"
install -m0644 providers/*.py "$appdir/providers/"
cp -a vendor "$appdir/vendor"
find "$appdir/vendor" -type d -exec chmod 755 {} +
find "$appdir/vendor" -type f -exec chmod 644 {} +
install -m0644 installer/icon.png "$appdir/icon.png"

install -Dpm0644 packaging/io.github.iz0fiu.DXClusterMap.desktop \
    %{buildroot}%{_datadir}/applications/io.github.iz0fiu.DXClusterMap.desktop
install -Dpm0644 packaging/io.github.iz0fiu.DXClusterMap.metainfo.xml \
    %{buildroot}%{_metainfodir}/io.github.iz0fiu.DXClusterMap.metainfo.xml
install -Dpm0644 packaging/icons/hicolor/256x256/apps/io.github.iz0fiu.DXClusterMap.png \
    %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/io.github.iz0fiu.DXClusterMap.png
install -Dpm0644 packaging/icons/hicolor/512x512/apps/io.github.iz0fiu.DXClusterMap.png \
    %{buildroot}%{_datadir}/icons/hicolor/512x512/apps/io.github.iz0fiu.DXClusterMap.png
install -Dpm0755 packaging/DXClusterMap.sh \
    %{buildroot}%{_bindir}/DXClusterMap

%check
grep -q '^__version__ = "%{version}"$' version.py
desktop-file-validate %{buildroot}%{_datadir}/applications/io.github.iz0fiu.DXClusterMap.desktop
appstream-util validate-relax --nonet %{buildroot}%{_metainfodir}/io.github.iz0fiu.DXClusterMap.metainfo.xml

%files
%license LICENSE
%doc README.md
%{_bindir}/DXClusterMap
%{_datadir}/%{name}/
%{_datadir}/applications/io.github.iz0fiu.DXClusterMap.desktop
%{_metainfodir}/io.github.iz0fiu.DXClusterMap.metainfo.xml
%{_datadir}/icons/hicolor/256x256/apps/io.github.iz0fiu.DXClusterMap.png
%{_datadir}/icons/hicolor/512x512/apps/io.github.iz0fiu.DXClusterMap.png

%changelog
* Wed Dec 30 2026 IZ0FIU - 2.7.1-1
- Release 2.7.1

* Mon Dec 28 2026 IZ0FIU - 2.7.0-1
- Initial package
