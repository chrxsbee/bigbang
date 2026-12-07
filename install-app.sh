#!/bin/bash
# Baut die App "priv.huncho" (mit Icon) nach ~/Applications – danach ins Dock ziehen.
cd "$(dirname "$0")"
DIR="$(pwd)"
APP="$HOME/Applications/priv.huncho.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp icon.icns "$APP/Contents/Resources/icon.icns"
cat > "$APP/Contents/MacOS/priv.huncho" <<EOS
#!/bin/bash
open -a Terminal "$DIR/priv.huncho.command"
EOS
chmod +x "$APP/Contents/MacOS/priv.huncho"
cat > "$APP/Contents/Info.plist" <<'EOS'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>priv.huncho</string>
<key>CFBundleDisplayName</key><string>priv.huncho</string>
<key>CFBundleExecutable</key><string>priv.huncho</string>
<key>CFBundleIdentifier</key><string>local.priv.huncho</string>
<key>CFBundleIconFile</key><string>icon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1.0</string>
</dict></plist>
EOS
xattr -dr com.apple.quarantine "$DIR" "$APP" 2>/dev/null
touch "$APP"
echo "✅ App erstellt: $APP"
echo "   Jetzt im Finder-Fenster 'priv.huncho' unten ins Dock ziehen."
open -R "$APP"
