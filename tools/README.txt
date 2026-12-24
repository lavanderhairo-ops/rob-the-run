ROB THE RUN
===========

Bring Rob Run models, characters and map areas into Blender.

Rob The Run is a fan-made tool. It is not made by, endorsed by or affiliated with the makers of Rob Run.
It contains NO game content. It reads the models from YOUR OWN Rob Run install, on your own PC.
It only reads game files. It never starts, changes or connects to the game.


WHAT YOU NEED
-------------
- Windows 10 or 11 (64-bit)
- Rob Run installed through Steam
- Blender 4.2 or newer
- .NET 8 Desktop Runtime. If it is missing, Windows offers the download the first time you open the app.
  (Direct link: https://dotnet.microsoft.com/download/dotnet/8.0 , "Desktop Runtime", x64)


INSTALL
-------
1. Unzip this folder anywhere you like, for example Documents\RobRunPorter.
   Keep everything inside together.
2. Open "Rob The Run.exe".
3. First start: the app finds Rob Run automatically (or click Change... and pick the folder that has
   ROB RUN.exe in it). Click "Read game files". This takes a few minutes and happens again only after
   a Rob Run update.

Blender add-on (needed for "Send to Blender"):
1. In Blender: Edit > Preferences > Add-ons > the drop-down arrow at the top right > Install from Disk.
2. Choose blender-addon\robrun_porter_addon.zip from this folder and enable "Rob The Run".
3. In the 3D View press N and open the "Rob Run" tab. It should say "Listening for the app".


USING IT
--------
Browse models     Search or pick a category, click a model to see it in 3D, then Send to Blender.
Character builder Pick outfit, skin color, tattoos, head, hair, headgear, backpack, keychain, held item and a pose or animation.
Maps              Pick a map, drag a box over the part you want, and send it.
                  Scroll to zoom the map, right-drag to move it, double-click to fit.
                  Tick or untick Ground, Buildings and props, and Small clutter.
                  On the Settlement maps, click a circle (a plot) to choose a house and fence for it.

3D view: drag to orbit, right-drag to pan, scroll to zoom, F to frame.


POSING IN BLENDER
-----------------
Characters come in with a posing rig and a tablet beside them that shows their face.
1. Select the character, press N, open the "Rob Run" tab and click Start posing.
2. Drag the hands, feet, body and head controls. Drag the dots on the tablet to change the face.
   Mirror left and right makes both sides of the face move together. The tablet never shows in renders.
3. The panel also has ready-made faces and hand poses, and sliders for the eyes and skin.
   Skin color and tattoo strength are under Skin. Pick the tattoos themselves in the app.
Characters from an older add-on: select one and click Add posing rig.
Only want the plain game bones? Untick "Posing rig on new characters".


WHERE THINGS GO
---------------
data\    catalogs and pictures made from your game files on first start
cache\   models you have previewed or sent (safe to delete; it fills again as needed)
To move the app, move the whole folder. To uninstall, delete the folder.


TROUBLESHOOTING
---------------
"Blender didn't receive the export"  Open Blender, enable the add-on, check the Rob Run tab says Listening.
Setup failed                         The reason is in data\setup-error.log. Make sure Rob Run is fully
                                     installed and up to date in Steam, then open the app again.
After a Rob Run update               The app notices and asks to read the game files again.


Not included in map exports: lights, Unity's built-in placeholder shapes (plain cubes, the water plane),
and player houses unless you place them on plots yourself.
