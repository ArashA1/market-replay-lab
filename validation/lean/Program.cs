using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using QuantConnect;
using QuantConnect.Data;
using QuantConnect.Data.Market;
using QuantConnect.Interfaces;
using QuantConnect.Orders;
using QuantConnect.Orders.Fees;
using QuantConnect.Orders.Fills;
using QuantConnect.Orders.Slippage;
using QuantConnect.Securities;
using QuantConnect.Securities.Equity;

internal static class Program
{
    private const string EvidenceSchema = "m7-independent-evidence-v1";
    private const string ApprovedCaseDigest =
        "4b7b3c7c9e205340bd0bbe398d2f34e23447f721d5dc03716ad4b71b5ffa3d0d";
    private const string EngineVersion = "QuantConnect.Lean-2.5.17924";
    private const string ScannerVersion = "m3-momentum-rvol-v2";
    private static readonly string[] SignalDates =
    [
        "2022-02-01", "2022-02-08", "2022-02-15", "2022-02-23", "2022-03-02", "2022-03-09"
    ];
    private static readonly string[] FinalInstruments =
    [
        "aaa", "ddd", "eee", "renamed", "spy-synthetic"
    ];
    private static readonly string[] ScannerConfiguration =
    [
        "lookback_completed_sessions=20",
        "relative_volume=latest_volume/median_prior_20",
        "minimum_close=5",
        "minimum_median_dollar_volume=10000000",
        "maximum_candidates=5"
    ];

    private static int Main(string[] args)
    {
        var evidenceOutput = Console.Out;
        Console.SetOut(TextWriter.Null);
        QuantConnect.Logging.Log.LogHandler = new QuantConnect.Logging.QueueLogHandler();
        try
        {
            ValidatePrecisionRankingInvariant();
            var casePath = ParseCasePath(args);
            var content = File.ReadAllBytes(casePath);
            if (content.Length is 0 or > 2_000_000)
            {
                throw new InvalidDataException("case file must contain between 1 and 2,000,000 bytes");
            }
            using var document = JsonDocument.Parse(content, new JsonDocumentOptions
            {
                AllowTrailingCommas = false,
                CommentHandling = JsonCommentHandling.Disallow,
                MaxDepth = 64
            });
            if (document.RootElement.TryGetProperty("schema", out var schema)
                && schema.ValueKind == JsonValueKind.String
                && schema.GetString() == "m7-real-data-lean-case-v4")
            {
                evidenceOutput.Write(RealDataValidation.Execute(content));
                return 0;
            }
            RejectProhibitedProperties(document.RootElement);
            var validationCase = JsonSerializer.Deserialize<ValidationCase>(content, JsonOptions.Read)
                ?? throw new InvalidDataException("case JSON is empty");
            ValidateCase(validationCase);
            var caseDigest = Convert.ToHexString(SHA256.HashData(content)).ToLowerInvariant();
            if (caseDigest != ApprovedCaseDigest)
            {
                throw new InvalidDataException(
                    "case differs from the approved digest-bound Slice 1 projection");
            }
            var signals = Scan(validationCase);
            var evidence = Execute(validationCase, signals, caseDigest);
            evidenceOutput.Write(CanonicalJson.Serialize(evidence));
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error);
            return 2;
        }
    }

    private static string ParseCasePath(string[] args)
    {
        if (args.Length != 2 || args[0] != "--case" || string.IsNullOrWhiteSpace(args[1]))
        {
            throw new ArgumentException("usage: LeanValidation --case PATH");
        }
        return args[1];
    }

    private static void RejectProhibitedProperties(JsonElement element)
    {
        var prohibited = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "holdout_observations", "holdout_seal", "seal", "commitment", "commitments",
            "release_request", "release_requests", "release_authority", "holdout_release"
        };
        if (element.ValueKind == JsonValueKind.Object)
        {
            foreach (var property in element.EnumerateObject())
            {
                if (prohibited.Contains(property.Name))
                {
                    throw new InvalidDataException($"prohibited case property: {property.Name}");
                }
                RejectProhibitedProperties(property.Value);
            }
        }
        else if (element.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in element.EnumerateArray())
            {
                RejectProhibitedProperties(item);
            }
        }
    }

    private static void ValidateCase(ValidationCase value)
    {
        if (value.SchemaVersion != "m7-independent-validation-v1")
        {
            throw new InvalidDataException("unsupported validation case schema");
        }
        if (value.EngineVersion != EngineVersion || value.ScannerVersion != ScannerVersion)
        {
            throw new InvalidDataException("case engine or scanner version differs from the pinned slice");
        }
        if (value.Sessions.Count != 55 || value.Sessions.Select(item => item.SessionDate).Distinct().Count() != 55)
        {
            throw new InvalidDataException("case must contain exactly 55 unique sessions");
        }
        var orderedSessions = value.Sessions.OrderBy(item => item.SessionDate, StringComparer.Ordinal).ToArray();
        if (!orderedSessions.Select(item => item.SessionDate).SequenceEqual(value.Sessions.Select(item => item.SessionDate)))
        {
            throw new InvalidDataException("sessions must be ordered");
        }
        if (orderedSessions[0].SessionDate != "2022-01-03" || orderedSessions[^1].SessionDate != "2022-03-22")
        {
            throw new InvalidDataException("case is not the approved sessions 0-54 range");
        }
        if (value.Sessions.Any(item =>
            !DateTimeOffset.TryParse(item.OpensAt, out var opensAt)
            || !DateTimeOffset.TryParse(item.ClosesAt, out var closesAt)
            || opensAt.UtcDateTime.ToString("yyyy-MM-dd") != item.SessionDate
            || closesAt.UtcDateTime.ToString("yyyy-MM-dd") != item.SessionDate))
        {
            throw new InvalidDataException("session timestamps must remain on the named session date");
        }
        var allowedDates = value.Sessions.Select(item => item.SessionDate).ToHashSet(StringComparer.Ordinal);
        if (value.Bars.Any(item => !allowedDates.Contains(item.SessionDate))
            || value.Actions.Any(item => !allowedDates.Contains(item.EffectiveSession)))
        {
            throw new InvalidDataException("case contains an observation outside sessions 0-54");
        }
        if (value.Memberships.Any(item => !allowedDates.Contains(item.EffectiveFrom)
            || (item.EffectiveTo is not null && !allowedDates.Contains(item.EffectiveTo))))
        {
            throw new InvalidDataException("case contains membership metadata outside sessions 0-54");
        }
        if (value.Actions.Any(item => item.Kind is not ("split" or "cash_dividend")))
        {
            throw new InvalidDataException("case contains an unapproved corporate-action kind");
        }
        if (value.Bars.Any(item => item.PriceBasis != "raw"))
        {
            throw new InvalidDataException("case must contain raw prices only");
        }
        if (value.ExpectedSignals.Count != SignalDates.Length
            || !value.ExpectedSignals.Select(item => item.SignalSession).SequenceEqual(SignalDates)
            || value.ExpectedSignals.Any(item => !allowedDates.Contains(item.EntrySession)
                || !allowedDates.Contains(item.ExitSession)
                || item.Candidates.Any(candidate => candidate.Window.Any(
                    input => !allowedDates.Contains(input.SessionDate)))))
        {
            throw new InvalidDataException(
                "signal schedules and raw inputs must stay inside sessions 0-54");
        }
        if (value.CriticalConflicts.Count != 1
            || value.CriticalConflicts[0] != new Exclusion("bbb", "unresolved critical data conflict"))
        {
            throw new InvalidDataException("case must retain exactly the critical bbb exclusion");
        }
        if (value.Bars.Any(item => item.InstrumentId == "bbb")
            || value.Actions.Any(item => item.InstrumentId == "bbb"))
        {
            throw new InvalidDataException("critically conflicted bbb observations are prohibited");
        }
        if (!value.Execution.InstrumentIds.SequenceEqual(FinalInstruments)
            || value.Execution.SignalSession != "2022-03-09"
            || value.Execution.EntrySession != "2022-03-10"
            || value.Execution.ExitSession != "2022-03-16"
            || ParseDecimal(value.Execution.InitialCash) != 100_000m
            || ParseDecimal(value.Execution.AllocationPerInstrument) != 0.19m
            || ParseDecimal(value.Execution.MaximumGrossExposure) != 0.95m
            || ParseDecimal(value.Execution.FeeSlippageReserve) != 0.05m
            || value.Execution.Currency != "USD")
        {
            throw new InvalidDataException("execution plan differs from the approved bounded cohort");
        }
        var expectedConfiguration = new[]
        {
            "exchange_hours=US-equity 09:30-16:00 America/New_York",
            "data_normalization=Raw",
            "fill_model=EquityFillModel",
            "fee_model=InteractiveBrokersFeeModel",
            "slippage_model=VolumeShareSlippageModel(0.025,0.1)",
            "long_only=true",
            "leverage=1",
            "whole_shares=true",
            "allocation_per_instrument=0.19",
            "maximum_gross_exposure=0.95",
            "fee_slippage_reserve=0.05"
        };
        if (!value.EngineConfiguration.SequenceEqual(expectedConfiguration))
        {
            throw new InvalidDataException("engine configuration differs from the approved controls");
        }
    }

    private static List<Signal> Scan(ValidationCase validationCase)
    {
        var sessions = validationCase.Sessions;
        var bars = validationCase.Bars.ToDictionary(
            item => (item.InstrumentId, item.SessionDate), item => item);
        var criticalIds = validationCase.CriticalConflicts
            .Select(item => item.InstrumentId).ToHashSet(StringComparer.Ordinal);
        var results = new List<Signal>();
        for (var run = 0; run < SignalDates.Length; run++)
        {
            var signalIndex = 20 + (run * 5);
            var signalDate = SignalDates[run];
            if (sessions[signalIndex].SessionDate != signalDate)
            {
                throw new InvalidDataException("canonical signal schedule changed");
            }
            var windowDates = sessions.Skip(signalIndex - 20).Take(21)
                .Select(item => item.SessionDate).ToArray();
            var candidates = new List<CalculatedCandidate>();
            var exclusions = new List<Exclusion>();
            foreach (var instrumentId in validationCase.UniverseInstrumentIds.Order(StringComparer.Ordinal))
            {
                if (criticalIds.Contains(instrumentId))
                {
                    exclusions.Add(new Exclusion(instrumentId, "unresolved critical data conflict"));
                    continue;
                }
                if (!validationCase.Memberships.Any(item => item.InstrumentId == instrumentId
                    && StringComparer.Ordinal.Compare(item.EffectiveFrom, signalDate) <= 0
                    && (item.EffectiveTo is null || StringComparer.Ordinal.Compare(signalDate, item.EffectiveTo) < 0)))
                {
                    exclusions.Add(new Exclusion(instrumentId, "not in the point-in-time universe"));
                    continue;
                }
                var window = new List<Bar>();
                foreach (var sessionDate in windowDates)
                {
                    if (!bars.TryGetValue((instrumentId, sessionDate), out var bar))
                    {
                        window.Clear();
                        break;
                    }
                    window.Add(bar);
                }
                if (window.Count != 21)
                {
                    exclusions.Add(new Exclusion(instrumentId, "missing bar in required 21-session window"));
                    continue;
                }
                var current = window[^1];
                if (ParseDecimal(current.Close) < 5m)
                {
                    exclusions.Add(new Exclusion(instrumentId, "close below $5 minimum"));
                    continue;
                }
                var prior = window.Take(20).ToArray();
                var medianDollarVolume = Median(prior.Select(item => ParseDecimal(item.Close) * item.Volume));
                if (medianDollarVolume < 10_000_000m)
                {
                    exclusions.Add(new Exclusion(instrumentId, "trailing median dollar volume below $10M"));
                    continue;
                }
                var medianVolume = Median(prior.Select(item => (decimal)item.Volume));
                if (medianVolume <= 0m)
                {
                    exclusions.Add(new Exclusion(instrumentId, "prior 20-session median volume is zero"));
                    continue;
                }
                var adjustedStart = ParseDecimal(prior[0].Close);
                foreach (var action in validationCase.Actions
                    .Where(item => item.InstrumentId == instrumentId && item.Kind == "split"
                        && StringComparer.Ordinal.Compare(prior[0].SessionDate, item.EffectiveSession) < 0
                        && StringComparer.Ordinal.Compare(item.EffectiveSession, signalDate) <= 0)
                    .OrderBy(item => item.EffectiveSession, StringComparer.Ordinal))
                {
                    adjustedStart /= ParseDecimal(action.SplitRatio
                        ?? throw new InvalidDataException("split action needs split_ratio"));
                }
                var momentum = (ParseDecimal(current.Close) / adjustedStart) - 1m;
                var relativeVolume = current.Volume / medianVolume;
                candidates.Add(new CalculatedCandidate(
                    new Candidate(
                        instrumentId,
                        current.Symbol,
                        0,
                        window.Select(item => new RawInput(item.SessionDate, D18(ParseDecimal(item.Close)), item.Volume)).ToList(),
                        D18(adjustedStart),
                        D18(medianVolume),
                        D18(medianDollarVolume),
                        D18(momentum),
                        D18(relativeVolume),
                        validationCase.DataVersion,
                        validationCase.ScannerVersion,
                        validationCase.SnapshotDigest),
                    momentum,
                    relativeVolume));
            }
            var rankedCandidates = RankCandidates(candidates);
            results.Add(new Signal(
                signalDate,
                sessions[signalIndex + 1].SessionDate,
                sessions[signalIndex + 5].SessionDate,
                rankedCandidates,
                exclusions.OrderBy(item => item.InstrumentId, StringComparer.Ordinal)
                    .ThenBy(item => item.Reason, StringComparer.Ordinal).ToList(),
                [.. ScannerConfiguration]));
        }
        return results;
    }

    private static List<Candidate> RankCandidates(IEnumerable<CalculatedCandidate> candidates)
        => candidates
            .OrderByDescending(item => item.Momentum)
            .ThenByDescending(item => item.RelativeVolume)
            .ThenBy(item => item.Evidence.InstrumentId, StringComparer.Ordinal)
            .Take(5)
            .Select((item, index) => item.Evidence with { Rank = index + 1 })
            .ToList();

    private static void ValidatePrecisionRankingInvariant()
    {
        const decimal high = 0.1234567890123456784m;
        const decimal low = 0.1234567890123456783m;
        Candidate Evidence(string instrumentId, decimal momentum) => new(
            instrumentId,
            instrumentId,
            0,
            [],
            D18(1m),
            D18(1m),
            D18(10_000_000m),
            D18(momentum),
            D18(1m),
            "near-tie-data",
            ScannerVersion,
            new string('0', 64));
        var ranked = RankCandidates(
        [
            new CalculatedCandidate(Evidence("a-low", low), low, 1m),
            new CalculatedCandidate(Evidence("z-high", high), high, 1m)
        ]);
        if (ranked[0].InstrumentId != "z-high" || ranked[0].Momentum != ranked[1].Momentum)
        {
            throw new InvalidDataException(
                "precision-28 ranking regression: values were quantized before sorting");
        }
    }

    private static Evidence Execute(ValidationCase validationCase, List<Signal> signals, string caseDigest)
    {
        var orders = new List<OrderEvidence>();
        var fills = new List<FillEvidence>();
        var fees = new List<FeeEvidence>();
        var slippage = new List<SlippageEvidence>();
        var cashEvents = new List<CashEvidence>();
        var holdings = new List<HoldingEvidence>();
        var portfolioValues = new List<PortfolioValueEvidence>();
        var finalIds = signals[^1].Candidates.Select(item => item.InstrumentId).ToArray();
        if (!finalIds.SequenceEqual(FinalInstruments))
        {
            return NewEvidence(validationCase, signals, caseDigest, orders, fills, fees, slippage,
                cashEvents, holdings, portfolioValues, "independently derived final cohort mismatch");
        }

        var exchangeHours = CreateUsEquityHours();
        var fillModel = new EquityFillModel();
        var feeModel = new InteractiveBrokersFeeModel(0m, 0m);
        var slippageModel = new VolumeShareSlippageModel(0.025m, 0.1m);
        var cash = ParseDecimal(validationCase.Execution.InitialCash);
        cashEvents.Add(new CashEvidence("initial", "2022-03-09T21:00:00Z", D18(cash), "USD"));
        portfolioValues.Add(new PortfolioValueEvidence(
            "initial", "2022-03-09T21:00:00Z", D18(cash), D18(0m), D18(cash)));

        var entryBars = validationCase.Bars.Where(item => item.SessionDate == "2022-03-10")
            .ToDictionary(item => item.InstrumentId, item => item, StringComparer.Ordinal);
        var exitBars = validationCase.Bars.Where(item => item.SessionDate == "2022-03-16")
            .ToDictionary(item => item.InstrumentId, item => item, StringComparer.Ordinal);
        var quantities = new Dictionary<string, int>(StringComparer.Ordinal);
        decimal entryGross = 0m;
        foreach (var instrumentId in FinalInstruments)
        {
            var reference = entryBars[instrumentId];
            var quantity = decimal.ToInt32(decimal.Floor(
                ParseDecimal(validationCase.Execution.InitialCash)
                * ParseDecimal(validationCase.Execution.AllocationPerInstrument)
                / ParseDecimal(reference.Open)));
            if (quantity <= 0)
            {
                throw new InvalidDataException("whole-share allocation produced no shares");
            }
            quantities[instrumentId] = quantity;
            var orderId = $"entry-{instrumentId}";
            var (security, config) = CreateSecurity(
                reference, exchangeHours, fillModel, feeModel, slippageModel);
            var order = new MarketOnOpenOrder(
                security.Symbol, quantity, new DateTime(2022, 3, 9, 21, 0, 0, DateTimeKind.Utc));
            var fill = FillAt(
                security, config, reference, order,
                new DateTime(2022, 3, 10, 14, 30, 0, DateTimeKind.Utc));
            var fee = feeModel.GetOrderFee(new OrderFeeParameters(security, order)).Value.Amount;
            var value = Math.Abs(fill.FillPrice * fill.FillQuantity);
            cash -= value + fee;
            entryGross += Math.Abs(ParseDecimal(reference.Open) * quantity);
            orders.Add(new OrderEvidence(orderId, instrumentId, "MOO", "BUY", quantity,
                "2022-03-09T21:00:00Z", "2022-03-10T14:30:00Z"));
            fills.Add(new FillEvidence(orderId, instrumentId, "2022-03-10T14:30:00Z", quantity,
                D18(fill.FillPrice), D18(value)));
            fees.Add(new FeeEvidence(orderId, D18(fee), "USD", "InteractiveBrokersFeeModel"));
            slippage.Add(new SlippageEvidence(orderId, D18(ParseDecimal(reference.Open)),
                D18(Math.Abs(fill.FillPrice - ParseDecimal(reference.Open))), D18(fill.FillPrice),
                "VolumeShareSlippageModel(0.025,0.1)"));
            holdings.Add(new HoldingEvidence("post-entry", "2022-03-10T14:30:00Z", instrumentId,
                quantity, D18(ParseDecimal(reference.Open)), D18(ParseDecimal(reference.Open) * quantity)));
        }
        if (entryGross > ParseDecimal(validationCase.Execution.InitialCash)
            * ParseDecimal(validationCase.Execution.MaximumGrossExposure) || cash <= 0m)
        {
            throw new InvalidDataException("entry cohort violates exposure or reserve controls");
        }
        cashEvents.Add(new CashEvidence("post-entry", "2022-03-10T14:30:00Z", D18(cash), "USD"));
        portfolioValues.Add(new PortfolioValueEvidence("post-entry", "2022-03-10T14:30:00Z",
            D18(cash), D18(entryGross), D18(cash + entryGross)));

        foreach (var instrumentId in FinalInstruments)
        {
            var reference = exitBars[instrumentId];
            var quantity = quantities[instrumentId];
            var orderId = $"exit-{instrumentId}";
            var (security, config) = CreateSecurity(
                reference, exchangeHours, fillModel, feeModel, slippageModel);
            var order = new MarketOnCloseOrder(
                security.Symbol, -quantity, new DateTime(2022, 3, 16, 19, 0, 0, DateTimeKind.Utc));
            var fill = FillAt(
                security, config, reference, order,
                new DateTime(2022, 3, 16, 20, 0, 0, DateTimeKind.Utc));
            var fee = feeModel.GetOrderFee(new OrderFeeParameters(security, order)).Value.Amount;
            var value = Math.Abs(fill.FillPrice * fill.FillQuantity);
            cash += value - fee;
            orders.Add(new OrderEvidence(orderId, instrumentId, "MOC", "SELL", quantity,
                "2022-03-16T19:00:00Z", "2022-03-16T20:00:00Z"));
            fills.Add(new FillEvidence(orderId, instrumentId, "2022-03-16T20:00:00Z", -quantity,
                D18(fill.FillPrice), D18(value)));
            fees.Add(new FeeEvidence(orderId, D18(fee), "USD", "InteractiveBrokersFeeModel"));
            slippage.Add(new SlippageEvidence(orderId, D18(ParseDecimal(reference.Close)),
                D18(Math.Abs(fill.FillPrice - ParseDecimal(reference.Close))), D18(fill.FillPrice),
                "VolumeShareSlippageModel(0.025,0.1)"));
            holdings.Add(new HoldingEvidence("post-exit", "2022-03-16T20:00:00Z", instrumentId,
                0, D18(ParseDecimal(reference.Close)), D18(0m)));
        }
        cashEvents.Add(new CashEvidence("post-exit", "2022-03-16T20:00:00Z", D18(cash), "USD"));
        portfolioValues.Add(new PortfolioValueEvidence(
            "post-exit", "2022-03-16T20:00:00Z", D18(cash), D18(0m), D18(cash)));
        return NewEvidence(validationCase, signals, caseDigest, orders, fills, fees, slippage,
            cashEvents, holdings, portfolioValues, null);
    }

    private static (Equity Security, SubscriptionDataConfig Config) CreateSecurity(
        Bar bar,
        SecurityExchangeHours exchangeHours,
        EquityFillModel fillModel,
        InteractiveBrokersFeeModel feeModel,
        VolumeShareSlippageModel slippageModel)
    {
        var symbol = new Symbol(
            SecurityIdentifier.GenerateEquity(new DateTime(2022, 1, 3), bar.Symbol, Market.USA),
            bar.Symbol);
        var config = new SubscriptionDataConfig(
            typeof(TradeBar), symbol, Resolution.Daily, TimeZones.NewYork, TimeZones.NewYork,
            false, false, false, false, TickType.Trade, true, DataNormalizationMode.Raw);
        var security = new Equity(
            exchangeHours,
            config,
            new Cash(Currencies.USD, 0m, 1m),
            SymbolProperties.GetDefault(Currencies.USD),
            new IdentityCurrencyConverter(Currencies.USD),
            RegisteredSecurityDataTypesProvider.Null,
            Exchange.ARCA);
        security.SetLeverage(1m);
        security.SetFillModel(fillModel);
        security.SetFeeModel(feeModel);
        security.SetSlippageModel(slippageModel);
        return (security, config);
    }

    private static OrderEvent FillAt(
        Equity security,
        SubscriptionDataConfig config,
        Bar bar,
        Order order,
        DateTime utcTime)
    {
        var timeKeeper = new TimeKeeper(utcTime, [TimeZones.NewYork]);
        security.SetLocalTimeKeeper(timeKeeper.GetLocalTimeKeeper(TimeZones.NewYork));
        var localDate = DateTime.ParseExact(bar.SessionDate, "yyyy-MM-dd", null);
        security.SetMarketPrice(new TradeBar(
            localDate, security.Symbol, ParseDecimal(bar.Open), ParseDecimal(bar.High),
            ParseDecimal(bar.Low), ParseDecimal(bar.Close), bar.Volume, Time.OneDay));
        var fillModel = (EquityFillModel)security.FillModel;
        var fill = fillModel.Fill(new FillModelParameters(
            security,
            order,
            new SingleConfigProvider(config),
            Time.OneDay,
            null,
            null)).Single();
        if (fill.Status != OrderStatus.Filled || fill.FillQuantity != order.Quantity || fill.FillPrice <= 0m)
        {
            throw new InvalidDataException($"LEAN {order.Type} model did not completely fill {bar.InstrumentId}");
        }
        return fill;
    }

    private static SecurityExchangeHours CreateUsEquityHours()
    {
        var hours = Enum.GetValues<DayOfWeek>().ToDictionary(
            day => day,
            day => day is DayOfWeek.Saturday or DayOfWeek.Sunday
                ? LocalMarketHours.ClosedAllDay(day)
                : new LocalMarketHours(day, new TimeSpan(9, 30, 0), new TimeSpan(16, 0, 0)));
        return new SecurityExchangeHours(
            TimeZones.NewYork,
            Array.Empty<DateTime>(),
            hours,
            new Dictionary<DateTime, TimeSpan>(),
            new Dictionary<DateTime, TimeSpan>(),
            Array.Empty<DateTime>());
    }

    private static Evidence NewEvidence(
        ValidationCase validationCase,
        List<Signal> signals,
        string caseDigest,
        List<OrderEvidence> orders,
        List<FillEvidence> fills,
        List<FeeEvidence> fees,
        List<SlippageEvidence> slippage,
        List<CashEvidence> cash,
        List<HoldingEvidence> holdings,
        List<PortfolioValueEvidence> portfolioValues,
        string? blockedReason) => new(
            EvidenceSchema,
            caseDigest,
            "QuantConnect LEAN",
            EngineVersion,
            validationCase.EngineConfiguration,
            validationCase.Sessions,
            signals,
            orders,
            fills,
            fees,
            slippage,
            cash,
            holdings,
            portfolioValues,
            blockedReason);

    private static decimal Median(IEnumerable<decimal> values)
    {
        var ordered = values.Order().ToArray();
        if (ordered.Length != 20)
        {
            throw new InvalidDataException("scanner median requires exactly 20 prior values");
        }
        return (ordered[9] + ordered[10]) / 2m;
    }

    private static decimal ParseDecimal(string value)
        => decimal.Parse(value, System.Globalization.CultureInfo.InvariantCulture);

    private static string D18(decimal value)
        => decimal.Round(value, 18, MidpointRounding.ToEven)
            .ToString("0.000000000000000000", System.Globalization.CultureInfo.InvariantCulture);
}

internal sealed class SingleConfigProvider(SubscriptionDataConfig config)
    : ISubscriptionDataConfigProvider
{
    public List<SubscriptionDataConfig> GetSubscriptionDataConfigs(
        Symbol? symbol = null, bool includeInternalConfigs = false)
    {
        _ = includeInternalConfigs;
        return symbol is null || symbol == config.Symbol ? [config] : [];
    }
}

internal static class JsonOptions
{
    internal static readonly JsonSerializerOptions Read = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = false,
        UnmappedMemberHandling = System.Text.Json.Serialization.JsonUnmappedMemberHandling.Disallow
    };
}

internal static class CanonicalJson
{
    internal static string Serialize<T>(T value)
    {
        var node = JsonSerializer.SerializeToNode(value, new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
            DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.Never
        }) ?? throw new InvalidDataException("could not serialize evidence");
        return Sort(node).ToJsonString(new JsonSerializerOptions { WriteIndented = false });
    }

    private static JsonNode Sort(JsonNode node)
    {
        if (node is JsonObject source)
        {
            var result = new JsonObject();
            foreach (var property in source.OrderBy(item => item.Key, StringComparer.Ordinal))
            {
                result[property.Key] = property.Value is null ? null : Sort(property.Value.DeepClone());
            }
            return result;
        }
        if (node is JsonArray array)
        {
            return new JsonArray(array.Select(item => item is null ? null : Sort(item.DeepClone())).ToArray());
        }
        return node;
    }
}

internal sealed record ValidationCase(
    string SchemaVersion,
    string PreHoldoutIdentity,
    string PreHoldoutDigest,
    string StrategyId,
    string StrategyVersion,
    string EngineVersion,
    string DataVersion,
    string ScannerVersion,
    string SnapshotDigest,
    List<Session> Sessions,
    List<Bar> Bars,
    List<CorporateAction> Actions,
    List<Membership> Memberships,
    List<string> UniverseInstrumentIds,
    List<Exclusion> CriticalConflicts,
    List<Signal> ExpectedSignals,
    ExecutionPlan Execution,
    List<string> EngineConfiguration);

internal sealed record Session(string SessionDate, string OpensAt, string ClosesAt);
internal sealed record Bar(
    string InstrumentId, string Symbol, string AssetClass, string SessionDate,
    string Open, string High, string Low, string Close, int Volume, string PriceBasis);
internal sealed record CorporateAction(
    string ActionId, string InstrumentId, string EffectiveSession, string Kind,
    string? SplitRatio, string? CashAmount);
internal sealed record Membership(string InstrumentId, string EffectiveFrom, string? EffectiveTo);
internal sealed record Exclusion(string InstrumentId, string Reason);
internal sealed record RawInput(string SessionDate, string Close, int Volume);
internal sealed record Candidate(
    string InstrumentId,
    string Symbol,
    int Rank,
    List<RawInput> Window,
    string AdjustedStartClose,
    string MedianVolume,
    string MedianDollarVolume,
    string Momentum,
    string RelativeVolume,
    string DataVersion,
    string ScannerVersion,
    string SnapshotDigest);
internal sealed record CalculatedCandidate(
    Candidate Evidence,
    decimal Momentum,
    decimal RelativeVolume);
internal sealed record Signal(
    string SignalSession,
    string EntrySession,
    string ExitSession,
    List<Candidate> Candidates,
    List<Exclusion> Exclusions,
    List<string> Configuration);
internal sealed record ExecutionPlan(
    string SignalSession,
    string EntrySession,
    string ExitSession,
    List<string> InstrumentIds,
    string InitialCash,
    string AllocationPerInstrument,
    string MaximumGrossExposure,
    string FeeSlippageReserve,
    string Currency);
internal sealed record OrderEvidence(
    string OrderId, string InstrumentId, string OrderType, string Side, int Quantity,
    string SubmittedAt, string ScheduledAt);
internal sealed record FillEvidence(
    string OrderId, string InstrumentId, string FilledAt, int Quantity, string Price, string Value);
internal sealed record FeeEvidence(string OrderId, string Amount, string Currency, string Model);
internal sealed record SlippageEvidence(
    string OrderId, string ReferencePrice, string AmountPerShare, string FillPrice, string Model);
internal sealed record CashEvidence(string EventId, string At, string Amount, string Currency);
internal sealed record HoldingEvidence(
    string EventId, string At, string InstrumentId, int Quantity, string MarketPrice, string MarketValue);
internal sealed record PortfolioValueEvidence(
    string EventId, string At, string Cash, string GrossExposure, string PortfolioValue);
internal sealed record Evidence(
    string SchemaVersion,
    string CaseDigest,
    string Engine,
    string EngineVersion,
    List<string> Configuration,
    List<Session> Sessions,
    List<Signal> Signals,
    List<OrderEvidence> Orders,
    List<FillEvidence> Fills,
    List<FeeEvidence> Fees,
    List<SlippageEvidence> Slippage,
    List<CashEvidence> Cash,
    List<HoldingEvidence> Holdings,
    List<PortfolioValueEvidence> PortfolioValues,
    string? ExecutionBlockedReason);
