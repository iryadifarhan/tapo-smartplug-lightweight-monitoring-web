package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
	_ "time/tzdata"

	"smart-plug-monitor/internal/energy"
	"smart-plug-monitor/internal/plug"
)

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}

func run(ctx context.Context, args []string) error {
	if len(args) != 0 {
		switch args[0] {
		case "healthcheck":
			port := os.Getenv("WEB_PORT")
			if port == "" {
				port = "8080"
			}
			return healthcheck(ctx, port)
		case "import-energy":
			return importCommand(ctx, args[1:])
		case "serve":
			if len(args) > 1 {
				return errors.New("serve does not accept arguments")
			}
		default:
			return errors.New("expected serve, healthcheck, or import-energy")
		}
	}
	cfg, err := loadSettings()
	if err != nil {
		return err
	}
	// Keep raw library errors out of logs. The adapter returns sanitized diagnostics.
	log.SetOutput(io.Discard)
	client := plug.NewClient()
	defer client.CloseIdleConnections()
	app, err := newApplication(ctx, cfg, "data", func(settings settings, def plug.Definition) plug.Unit {
		return plug.NewDevice(def.Address, settings.username, settings.password, client)
	})
	if err != nil {
		return err
	}
	defer app.Close()

	server := &http.Server{
		Addr: ":" + strconv.Itoa(cfg.Port), Handler: app.handler(),
		ReadHeaderTimeout: 5 * time.Second, IdleTimeout: 60 * time.Second,
	}
	done := make(chan error, 1)
	go func() { done <- server.ListenAndServe() }()
	select {
	case err := <-done:
		if errors.Is(err, http.ErrServerClosed) {
			return nil
		}
		return err
	case <-ctx.Done():
		shutdown, cancel := context.WithTimeout(context.Background(), 8*time.Second)
		defer cancel()
		return server.Shutdown(shutdown)
	}
}

func healthcheck(ctx context.Context, port string) error {
	request, err := http.NewRequestWithContext(ctx, http.MethodGet, "http://127.0.0.1:"+port+"/api/health", nil)
	if err != nil {
		return err
	}
	client := &http.Client{Timeout: 3 * time.Second}
	resp, err := client.Do(request)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("health HTTP %d", resp.StatusCode)
	}
	return nil
}

func importCommand(ctx context.Context, args []string) error {
	options := flag.NewFlagSet("import-energy", flag.ContinueOnError)
	id := options.String("plug-id", "", "configured plug ID")
	zoneName := options.String("timezone", "", "export's IANA timezone")
	dryRun := options.Bool("dry-run", false, "preview without writing")
	var flags, inputs []string
	for i := 0; i < len(args); i++ {
		arg := args[i]
		if arg == "--" {
			inputs = append(inputs, args[i+1:]...)
			break
		}
		if arg == "-" || !strings.HasPrefix(arg, "-") {
			inputs = append(inputs, arg)
			continue
		}
		flags = append(flags, arg)
		if arg == "--plug-id" || arg == "-plug-id" || arg == "--timezone" || arg == "-timezone" {
			if i+1 == len(args) {
				return fmt.Errorf("missing value for %s", arg)
			}
			i++
			flags = append(flags, args[i])
		}
	}
	if err := options.Parse(flags); err != nil {
		return err
	}
	if *id == "" || *zoneName == "" || len(inputs) != 1 {
		return errors.New("usage: import-energy --plug-id ID --timezone ZONE [--dry-run] FILE_OR_-")
	}
	zone, err := time.LoadLocation(*zoneName)
	if err != nil || *zoneName == "Local" {
		return errors.New("Import failed: provide a valid IANA time zone")
	}
	cfg, err := loadSettings()
	if err != nil {
		return err
	}
	found := false
	for _, p := range cfg.devices {
		if p.ID == *id {
			found = true
			break
		}
	}
	if !found {
		return fmt.Errorf("Import failed: unknown plug ID %q. See /api/plugs.", *id)
	}
	var source io.Reader = os.Stdin
	if inputs[0] != "-" {
		file, err := os.Open(inputs[0])
		if err != nil {
			return err
		}
		defer file.Close()
		source = file
	}
	sheets, changed, err := energy.Import(ctx, filepath.Join("data", importFile), *id, source, zone, *dryRun)
	if err != nil {
		return fmt.Errorf("Import failed: %w", err)
	}
	selected, total, hours, days := energy.Summarize(sheets)
	fmt.Printf("Plug %q, export time zone %s\nRead %d hourly and %d daily totals.\n", *id, zone.String(), hours, days)
	fmt.Printf("Workbook covers %s to %s (UTC).\n", selected[0].Start, selected[len(selected)-1].End)
	fmt.Printf("Workbook total after resolving sheet overlap: %s kWh.\n", strings.TrimRight(strings.TrimRight(total.FloatString(28), "0"), "."))
	if *dryRun {
		fmt.Println("Dry run. No energy totals written.")
	} else {
		fmt.Printf("Saved %d new or updated totals on the data volume.\n", changed)
	}
	return nil
}
