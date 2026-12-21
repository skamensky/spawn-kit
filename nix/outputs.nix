inputs@{
  self,
  nixpkgs,
  home-manager,
  ...
}:
let
  lib = nixpkgs.lib;
  systems = [
    "x86_64-linux"
    "aarch64-linux"
  ];
  forSystems = lib.genAttrs systems;
  registry = builtins.fromJSON (builtins.readFile ../hosts/registry.json);
  profiles = builtins.attrNames registry;
  pkgsFor =
    system:
    import nixpkgs {
      inherit system;
      config.allowUnfree = true;
      # Shmuel accepted the NVIDIA driver license (2026-11-03) for the host GPU libraries.
      config.nvidia.acceptLicense = true;
    };
  modulesFor =
    profile:
    [
      ./users/shmuel.nix
      ../hosts/default/home.nix
    ]
    ++ lib.optional (profile != "default") (../hosts + "/${profile}/home.nix");
  mkHome =
    system: profile: isNixOS:
    home-manager.lib.homeManagerConfiguration {
      pkgs = pkgsFor system;
      extraSpecialArgs = {
        inherit inputs isNixOS;
        hostProfile = profile;
      };
      modules = modulesFor profile;
    };
  homeName =
    system: profile: isNixOS:
    "shmuel@${profile}-${system}${lib.optionalString isNixOS "-nixos"}";
  selectProfile =
    hostname: environment:
    lib.findFirst (
      profile:
      builtins.elem (lib.toLower hostname) registry.${profile}.hostnames
      && builtins.elem environment registry.${profile}.environments
    ) "default" profiles;
in
{
  lib = {
    inherit
      systems
      profiles
      registry
      selectProfile
      mkHome
      modulesFor
      ;
  };

  homeConfigurations = lib.listToAttrs (
    lib.concatMap (
      system:
      lib.concatMap (
        profile:
        map
          (isNixOS: {
            name = homeName system profile isNixOS;
            value = mkHome system profile isNixOS;
          })
          [
            false
            true
          ]
      ) profiles
    ) systems
  );

  homeManagerModules.default = import ./modules/home;
  nixosModules = {
    default = { config, pkgs, ... }: {
      imports = [ home-manager.nixosModules.home-manager ];
      nixpkgs.config.allowUnfree = lib.mkDefault true;
      security.pki.caCertificateBlacklist = [
        "Comodo AAA Services root"
        "emSign ECC Root CA - G3"
        "emSign Root TLS CA - G3"
        "emSign Root CS CA - G3"
      ];
      environment.etc."spawnkit/enabled".text = builtins.toJSON {
        repository = "https://github.com/skamensky/spawn-kit";
        profile = selectProfile config.networking.hostName "nixos";
      };
      # Same cache Ansible configures on Ubuntu for the llm-agents flake input.
      nix.settings = {
        extra-substituters = [ "https://cache.numtide.com" ];
        extra-trusted-public-keys = [
          "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g="
        ];
      };
      # mise downloads ordinary Linux binaries outside the Nix store.
      programs.nix-ld = {
        enable = true;
        libraries = with pkgs; [
          stdenv.cc.cc.lib
          zlib
          openssl
          libffi
          sqlite
          bzip2
          xz
          readline
          ncurses
          libxcrypt
        ];
      };
      home-manager = {
        useGlobalPkgs = true;
        useUserPackages = true;
        extraSpecialArgs = {
          inherit inputs;
          isNixOS = true;
          hostProfile = selectProfile config.networking.hostName "nixos";
        };
        users.shmuel.imports = modulesFor (selectProfile config.networking.hostName "nixos");
      };
    };
    ssh = import ./modules/nixos/ssh.nix;
    docker = import ./modules/nixos/docker.nix;
  };

  packages = forSystems (
    system:
    let
      pkgs = pkgsFor system;
    in
    {
      # Only the ansible.windows collection from the community bundle, for guest-apply.
      ansible-windows = pkgs.runCommand "ansible-windows-collection" { } ''
        mkdir -p "$out/ansible_collections/ansible"
        cp -r ${pkgs.python3Packages.ansible}/${pkgs.python3.sitePackages}/ansible_collections/ansible/windows "$out/ansible_collections/ansible/"
      '';
      home-config = pkgs.writeShellApplication {
        name = "home-config";
        runtimeInputs = [
          pkgs.python3
          pkgs.nix
          pkgs.git
        ];
        text = ''
          exec python3 ${../scripts/home-config.py} "$@"
        '';
      };
      host-config = pkgs.writeShellApplication {
        name = "host-config";
        runtimeInputs = [
          (pkgs.python3.withPackages (p: [
            p.pyyaml
            p.jinja2
          ]))
          pkgs.python3Packages.ansible-core
          pkgs.libnotify
          pkgs.git
          pkgs.xorriso
        ];
        text = ''
          export ANSIBLE_COLLECTIONS_PATH=${self.packages.${system}.ansible-windows}
          exec python3 ${../scripts}/host-config.py "$@"
        '';
      };
      # go2rtc for home-control's Xiaomi battery camera: its speaker channel accepts a browser
      # microphone (resampled to the camera's 16 kHz A-law). Cut from nixpkgs-unstable's 1.11.0.
      go2rtc =
        let
          upstream = inputs.nixpkgs-unstable.legacyPackages.${system}.go2rtc;
        in
        assert lib.assertMsg (upstream.version == "1.11.0")
          "go2rtc moved to ${upstream.version}: rebase nix/packages/go2rtc-xiaomi-speaker.patch";
        upstream.overrideAttrs (old: {
          patches = (old.patches or [ ]) ++ [ ./packages/go2rtc-xiaomi-speaker.patch ];
        });
      default = self.packages.${system}.home-config;
    }
  );

  apps = forSystems (system: {
    home-config = {
      type = "app";
      program = "${self.packages.${system}.home-config}/bin/home-config";
      meta.description = "Build, check or activate the detected Home Manager profile";
    };
    host-config = {
      type = "app";
      program = "${self.packages.${system}.host-config}/bin/host-config";
      meta.description = "Inspect, preview or explicitly apply Ubuntu host and VM configuration";
    };
    default = self.apps.${system}.home-config;
  });

  formatter = forSystems (system: (pkgsFor system).nixfmt);

  checks = forSystems (
    system:
    let
      pkgs = pkgsFor system;
    in
    (lib.genAttrs profiles (
      profile: self.homeConfigurations.${homeName system profile false}.activationPackage
    ))
    // {
      bootstrap-tests =
        pkgs.runCommand "spawnkit-bootstrap-tests"
          {
            nativeBuildInputs = [
              pkgs.python3
              pkgs.git
              pkgs.openssl
            ];
          }
          ''
            export HOME="$TMPDIR/home"
            mkdir -p "$HOME"
            cp -r ${../scripts} scripts
            cp -r ${../tests} tests
            mkdir -p nix/modules/home
            cp ${./modules/home/claude-login.py} nix/modules/home/claude-login.py
            chmod -R u+w scripts tests
            python3 -m unittest discover -s tests -v
            touch "$out"
          '';
      host-tests =
        pkgs.runCommand "spawnkit-host-tests"
          {
            nativeBuildInputs = [
              (pkgs.python3.withPackages (p: [
                p.pyyaml
                p.jinja2
              ]))
              pkgs.python3Packages.ansible-core
              pkgs.libvirt
              pkgs.git
              pkgs.xorriso
            ];
          }
          ''
            export HOME="$TMPDIR/home"
            export ANSIBLE_COLLECTIONS_PATH=${self.packages.${system}.ansible-windows}
            mkdir -p "$HOME"
            cp -r ${../.} source
            chmod -R u+w source
            cd source
            export SPAWNKIT_REPO="$PWD"
            export SPAWNKIT_SOURCE_REVISION=source-check
            python3 -m unittest discover -s tests/host -v
            python3 scripts/host-config.py check --repo "$PWD" --host default
            python3 scripts/host-config.py check --repo "$PWD" --host laptop-ubuntu
            python3 scripts/host-config.py render --repo "$PWD" --host laptop-ubuntu --vars-file tests/host/gpu.yml --output "$TMPDIR/render"
            virt-xml-validate "$TMPDIR/render/windows.xml" domain
            touch "$out"
          '';
      nixos-module =
        let
          evaluated = lib.nixosSystem {
            inherit system;
            modules = [
              self.nixosModules.default
              self.nixosModules.ssh
              self.nixosModules.docker
              {
                boot.isContainer = true;
                networking.hostName = "unrecognized-test-host";
                system.stateVersion = "26.05";
                nixpkgs.config.allowUnfree = true;
                users.users.shmuel = {
                  isNormalUser = true;
                  home = "/home/shmuel";
                };
              }
            ];
          };
        in
        assert evaluated.config.home-manager.users.shmuel.personal.profile == "default";
        assert evaluated.config.services.openssh.enable;
        assert evaluated.config.virtualisation.docker.enable;
        assert evaluated.config.programs.nix-ld.enable;
        assert evaluated.config.home-manager.users.shmuel.home.activationPackage.drvPath != "";
        pkgs.runCommand "nixos-module-evaluation" { } "touch $out";
      # Launchers whose Nix app would silently ignore dconf or Plasma's Qt style fail the check.
      desktop-integration =
        pkgs.runCommand "spawnkit-desktop-integration" { nativeBuildInputs = [ pkgs.python3 ]; }
          ''
            python3 ${../scripts/desktop-check.py} ${
              self.homeConfigurations.${homeName system "laptop-ubuntu" false}.config.home.path
            }
            touch "$out"
          '';
      # The installed CLI (flake.lock) and a fresh checkout (repositories.json) use one revision.
      tool-pins =
        let
          declared =
            (builtins.fromJSON (builtins.readFile ../config/repositories.json)).google-automation.revision;
        in
        assert lib.assertMsg (inputs.google-automation.rev == declared)
          "flake.lock google-automation ${inputs.google-automation.rev} differs from config/repositories.json ${declared}";
        pkgs.runCommand "tool-pin-consistency" { } "touch $out";
    }
  );
}
