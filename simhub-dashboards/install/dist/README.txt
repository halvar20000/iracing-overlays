User.CASCommunity.dll in this folder is the CAS Community SimHub plugin.
The installer (..\Install CAS Plugin.bat) copies it into the SimHub folder.

It is built from ..\..\plugin (CASCommunity.csproj):
  - Windows with Visual Studio 2022: open CASCommunity.sln, Build (Release).
  - Or anywhere with the .NET SDK and a copy of the SimHub folder in plugin\refs\:
      dotnet build plugin/CASCommunity.csproj -c Release
The build copies the DLL here.

SimHub only loads plugin DLLs whose file name starts with "User.".
