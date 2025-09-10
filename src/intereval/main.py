from InquirerPy import inquirer
from InquirerPy.validator import NumberValidator
import ollama
import yaml
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
import frontmatter
import os
import json
from importlib import resources

import argparse

from datetime import datetime

console = Console()

def run_interactive_session():
    """Guides the user through an interactive session to create and run an evaluation."""
    console.print("[bold green]Welcome to the LLM Evaluation Tool![/bold green]")

    evaluation_mode = get_evaluation_mode()
    console.print(f"Selected evaluation mode: {evaluation_mode}")

    prompts = []
    models = []

    if evaluation_mode == "one-prompt-many-models":
        prompts = [get_prompt()]
        models = get_models()
    elif evaluation_mode == "many-prompts-one-model":
        prompts = get_prompts()
        models = [get_model()]

    eval_type_choice = inquirer.select(
        message="What type of evaluation would you like to perform?",
        choices=["Expected Response", "Instruction-Based"],
    ).execute()

    if eval_type_choice == "Expected Response":
        eval_type = "expected_response"
        message = "Enter the expected 'golden' response"
    else:
        eval_type = "instruction_based"
        message = "Enter the evaluation instructions (criteria or rubric)"

    eval_input = get_evaluation_instructions(message)
    eval_model = get_eval_model()
    runs = get_runs()

    prompt_files = save_prompts(prompts)
    eval_instructions_file = save_evaluation_instructions(eval_input)

    config = {
        "evaluation_mode": evaluation_mode,
        "prompt_files": prompt_files,
        "models": models,
        "evaluation": {
            "type": eval_type,
            "instructions_file": eval_instructions_file,
        },
        "eval_model": eval_model,
        "runs": runs,
    }

    config_filename = save_configuration(config)

    should_continue = inquirer.confirm(
        message="Do you want to run the evaluation now?", default=True
    ).execute()
    if should_continue:
        results_file = run_evaluations(config_filename)
        present_results(results_file)


def main():
    """Main function for the application."""
    parser = argparse.ArgumentParser(
        description="LLM Evaluation Tool - A command-line tool for evaluating and comparing Large Language Models (LLMs).",
        epilog='''
Usage examples:

  - Run in interactive mode:
    $ python main.py

  - Run an evaluation from a configuration file:
    $ python main.py --config path/to/your/config.yaml

  - Present results from a results file:
    $ python main.py --present path/to/your/results.json

  - Run a non-interactive evaluation for a single prompt against multiple models:
    $ python main.py --mode one-prompt --prompt "What is the capital of France?" --models llama3 qwen:7b --eval-prompt "Is the answer Paris?" --eval-model llama3
''',
        formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--config", help="The path to a configuration file to run.")
    parser.add_argument("--present", help="The path to a results file to present.")
    parser.add_argument("--mode", choices=["one-prompt-many-models", "many-prompts-one-model"], help="Evaluation mode for non-interactive runs.")
    parser.add_argument("--prompt", nargs="+", help="The prompt(s) to use for the evaluation.")
    parser.add_argument("--models", nargs="+", help="A list of models to test against.")
    
    eval_group = parser.add_mutually_exclusive_group()
    eval_group.add_argument("--expected-response", help="The expected 'golden' response for evaluation.")
    eval_group.add_argument("--instructions", help="The evaluation instructions, criteria, or rubric.")

    parser.add_argument("--eval-model", help="The model to use for the evaluation.")
    parser.add_argument("--runs", type=int, default=1, help="The number of times to run the evaluation.")
    args = parser.parse_args()

    if args.config:
        results_file = run_evaluations(args.config)
        present_results(results_file)
        return

    if args.present:
        present_results(args.present)
        return

    if args.mode:
        # Non-interactive mode
        if not all([args.prompt, args.models, (args.expected_response or args.instructions), args.eval_model]):
            console.print("[bold red]Error: For non-interactive mode, you must provide --prompt, --models, --eval-model, and either --expected-response or --instructions.[/bold red]")
            return

        prompts = args.prompt
        if args.mode == "one-prompt-many-models":
            if len(args.prompt) > 1:
                console.print("[bold yellow]Warning: Multiple prompts provided for one-prompt mode. Using the first one.[/bold yellow]")
                prompts = [args.prompt[0]]
        
        models = args.models
        if args.mode == "many-prompts-one-model":
            if len(args.models) > 1:
                console.print("[bold yellow]Warning: Multiple models provided for many-prompts mode. Using the first one.[/bold yellow]")
                models = [args.models[0]]

        eval_type = "expected_response" if args.expected_response else "instruction_based"
        eval_input = args.expected_response or args.instructions
        
        prompt_files = save_prompts(prompts)
        eval_instructions_file = save_evaluation_instructions(eval_input)

        config = {
            "evaluation_mode": args.mode,
            "prompt_files": prompt_files,
            "models": models,
            "evaluation": {
                "type": eval_type,
                "instructions_file": eval_instructions_file,
            },
            "eval_model": args.eval_model,
            "runs": args.runs,
        }

        config_filename = save_configuration(config)
        console.print(f"Running evaluation with config: {config_filename}")
        results_file = run_evaluations(config_filename)
        present_results(results_file)
    else:
        # Interactive mode
        run_interactive_session()

def _evaluate_response(prompt, response_content, eval_type, template, eval_instructions, eval_model):
    """Helper function to perform evaluation on a single response."""
    if eval_type == "expected_response":
        json_eval_prompt = template.format(
            prompt=prompt,
            response_content=response_content,
            expected_response=eval_instructions
        )
    else:  # instruction_based
        json_eval_prompt = template.format(
            prompt=prompt,
            response_content=response_content,
            instructions=eval_instructions
        )

    eval_messages = [{"role": "user", "content": json_eval_prompt}]

    evaluation_response = ollama.chat(
        model=eval_model,
        messages=eval_messages,
        format="json"
    )
    evaluation_content = evaluation_response["message"]["content"]

    try:
        evaluation_json = json.loads(evaluation_content)
        score = evaluation_json.get("score")
        rationale = evaluation_json.get("rationale")
        if score is None:
            score = 0
    except json.JSONDecodeError:
        score = 0
        rationale = evaluation_content

    return {
        "evaluation": evaluation_content,
        "score": score,
        "rationale": rationale,
    }

def run_evaluations(config_file):
    """Runs the evaluations based on a configuration file."""
    with open(config_file, "r") as f:
        config = yaml.safe_load(f)

    prompts = []
    for prompt_file in config["prompt_files"]:
        with open(prompt_file, "r") as f:
            post = frontmatter.load(f)
            prompts.append(post.content)

    eval_config = config["evaluation"]
    eval_type = eval_config["type"]

    with open(eval_config["instructions_file"], "r") as f:
        post = frontmatter.load(f)
        eval_instructions = post.content

    if eval_type == "expected_response":
        template = resources.read_text("src.intereval.templates", "expected_response_template.txt")
    else:  # instruction_based
        template = resources.read_text("src.intereval.templates", "instruction_based_template.txt")

    results = []
    is_one_prompt_mode = config.get("evaluation_mode") == "one-prompt-many-models"

    if is_one_prompt_mode and prompts:
        prompt = prompts[0]
        raw_responses = []

        console.print(Rule("[bold blue]Gathering Responses[/bold blue]"))
        for run in range(config.get("runs", 1)):
            console.print(Rule(f"[bold blue]Starting Run {run + 1}/{config.get('runs', 1)}[/bold blue]"))
            for model in config["models"]:
                try:
                    console.print(f"Generating response from [bold cyan]{model}[/bold cyan]...")
                    response = ollama.chat(model=model, messages=[{"role": "user", "content": prompt}])
                    response_content = response["message"]["content"]
                    raw_responses.append({"run": run + 1, "prompt": prompt, "model": model, "response": response_content})

                    panel = Panel(
                        response_content,
                        title=f"[bold cyan]Response from {model}[/bold cyan]",
                        subtitle=f"[dim]Prompt: '{prompt[:100]}...'[/dim]",
                        border_style="yellow"
                    )
                    console.print(panel)
                except Exception as e:
                    console.print(f"[bold red]Error generating response from {model}: {e}[/bold red]")
                    results.append({"run": run + 1, "prompt": prompt, "model": model, "response": "Error", "evaluation": str(e), "score": 0, "rationale": "Error during generation."})

        console.print(Rule("[bold blue]Evaluating Responses[/bold blue]"))
        for item in raw_responses:
            model = item["model"]
            response_content = item["response"]
            try:
                eval_model_name = config["eval_model"]
                console.print(f"Using [bold yellow]{eval_model_name}[/bold yellow] to evaluate response from [bold cyan]{model}[/bold cyan]...")
                eval_result = _evaluate_response(prompt, response_content, eval_type, template, eval_instructions, eval_model_name)

                results.append({"run": item["run"], "prompt": prompt, "model": model, "response": response_content, **eval_result})

                output_content = f"""[bold]Response:[/bold]\n{response_content}\n
[bold]Evaluation Score:[/bold] {eval_result['score']}
[bold]Evaluation Rationale:[/bold]\n{eval_result['rationale']} """
                panel = Panel(output_content, title=f"[bold cyan]Model: {model}[/bold cyan]", subtitle=f"[dim]Prompt: '{prompt[:100]}...'[/dim]", border_style="green")
                console.print(panel)
            except Exception as e:
                console.print(f"[bold red]Error during evaluation for {model}: {e}[/bold red]")
                results.append({"run": item["run"], "prompt": prompt, "model": model, "response": response_content, "evaluation": str(e), "score": 0, "rationale": "Error during evaluation."})
    else:
        # many-prompts-one-model
        raw_responses = []
        console.print(Rule("[bold blue]Gathering Responses[/bold blue]"))
        for run in range(config.get("runs", 1)):
            console.print(Rule(f"[bold blue]Starting Run {run + 1}/{config.get('runs', 1)}[/bold blue]"))
            for model in config["models"]:
                for prompt in prompts:
                    try:
                        console.print(f"Generating response from [bold cyan]{model}[/bold cyan] on prompt '{prompt[:50]}...'")
                        response = ollama.chat(model=model, messages=[{"role": "user", "content": prompt}])
                        response_content = response["message"]["content"]
                        raw_responses.append({"run": run + 1, "prompt": prompt, "model": model, "response": response_content})

                        panel = Panel(
                            response_content,
                            title=f"[bold cyan]Response from {model}[/bold cyan]",
                            subtitle=f"[dim]Prompt: '{prompt[:100]}...'[/dim]",
                            border_style="yellow"
                        )
                        console.print(panel)
                    except Exception as e:
                        console.print(f"[bold red]Error generating response from {model} for prompt '{prompt[:50]}...': {e}[/bold red]")
                        results.append({"run": run + 1, "prompt": prompt, "model": model, "response": "Error", "evaluation": str(e), "score": 0, "rationale": "Error during generation."})

        console.print(Rule("[bold blue]Evaluating Responses[/bold blue]"))
        for item in raw_responses:
            model = item["model"]
            prompt = item["prompt"]
            response_content = item["response"]
            try:
                eval_model_name = config["eval_model"]
                console.print(f"Using [bold yellow]{eval_model_name}[/bold yellow] to evaluate response from [bold cyan]{model}[/bold cyan] for prompt '{prompt[:50]}...'")
                eval_result = _evaluate_response(prompt, response_content, eval_type, template, eval_instructions, eval_model_name)

                results.append({"run": item["run"], "prompt": prompt, "model": model, "response": response_content, **eval_result})

                output_content = f"""[bold]Response:[/bold]\n{response_content}\n
[bold]Evaluation Score:[/bold] {eval_result['score']}
[bold]Evaluation Rationale:[/bold]\n{eval_result['rationale']} """
                panel = Panel(output_content, title=f"[bold cyan]Model: {model}[/bold cyan]", subtitle=f"[dim]Prompt: '{prompt[:100]}...'[/dim]", border_style="green")
                console.print(panel)
            except Exception as e:
                console.print(f"[bold red]Error during evaluation for {model} on prompt '{prompt[:50]}...': {e}[/bold red]")
                results.append({"run": item["run"], "prompt": prompt, "model": model, "response": response_content, "evaluation": str(e), "score": 0, "rationale": "Error during evaluation."})

    return save_results(config_file, config, results)


def save_results(config_file, config, results):
    """Saves the results and configuration to a JSON file."""
    os.makedirs("results", exist_ok=True)
    config_basename = os.path.basename(config_file)
    results_filename = f"results/results_{config_basename.replace('config_', '').replace('.yaml', '.json')}"
    data_to_save = {
        "configuration": config,
        "results": results,
    }
    with open(results_filename, "w") as f:
        json.dump(data_to_save, f, indent=4)
    console.print(f"[bold green]Results saved to {results_filename}[/bold green]")
    return results_filename

def present_results(results_file):
    """Presents the results to the user."""
    with open(results_file, "r") as f:
        data = json.load(f)

    results = data["results"]
    config = data["configuration"]

    for result in results:
        score = result.get("score")
        result["score"] = int(score if score is not None else 0)

    runs = config.get("runs", 1)
    mode = config.get("evaluation_mode", "")

    is_one_prompt_mode = mode == "one-prompt-many-models"
    
    title_entity = "Model" if is_one_prompt_mode else "Prompt"
    title = f"{title_entity} Ranking"
    grouping_key = "model" if is_one_prompt_mode else "prompt"
    
    table = Table(title=title)
    
    if is_one_prompt_mode:
        table.add_column("Model", justify="right", style="cyan", no_wrap=True)
    else:
        table.add_column("Prompt", justify="left", style="cyan")

    if runs > 1:
        table.title += f" (Averaged over {runs} runs)"
        table.add_column("Average Score", justify="right", style="green")
        
        scores = {}
        for result in results:
            key = result[grouping_key]
            if key not in scores:
                scores[key] = []
            scores[key].append(result["score"])

        processed_results = []
        for key, score_list in scores.items():
            avg_score = sum(score_list) / len(score_list)
            processed_results.append({grouping_key: key, "score": avg_score})
        
        sorted_results = sorted(processed_results, key=lambda x: x["score"], reverse=True)

        for res in sorted_results:
            table.add_row(res[grouping_key], f"{res['score']:.2f}")

    else:
        table.add_column("Score", justify="right", style="green")
        table.add_column("Rationale", justify="left", style="white")

        sorted_results = sorted(results, key=lambda x: x["score"], reverse=True)

        for res in sorted_results:
            table.add_row(res[grouping_key], str(res["score"]), res.get("rationale", "N/A"))

    console.print(table)

def save_evaluation_instructions(prompt):
    """Saves the evaluation instructions to a Markdown file."""
    os.makedirs("eval_prompts", exist_ok=True)
    now = datetime.now()
    slug = "-".join(prompt.lower().split()[:5])
    prompt_filename = f"eval_prompts/eval_prompt_{now.strftime('%Y%m%d_%H%M%S')}_{slug}.md"
    post = frontmatter.Post(prompt)
    with open(prompt_filename, 'w', encoding='utf-8') as f:
        f.write(frontmatter.dumps(post))
    console.print(f"[bold green]Evaluation prompt saved to {prompt_filename}[/bold green]")
    return prompt_filename

def save_prompts(prompts):
    """Saves the prompts to Markdown files."""
    os.makedirs("prompts", exist_ok=True)
    prompt_files = []
    for i, prompt_content in enumerate(prompts):
        now = datetime.now()
        slug = "-".join(prompt_content.lower().split()[:5])
        prompt_filename = f"prompts/prompt_{now.strftime('%Y%m%d_%H%M%S')}_{slug}.md"
        post = frontmatter.Post(prompt_content)
        with open(prompt_filename, 'w', encoding='utf-8') as f:
            f.write(frontmatter.dumps(post))
        prompt_files.append(prompt_filename)
        console.print(f"[bold green]Prompt saved to {prompt_filename}[/bold green]")
    return prompt_files

def save_configuration(config):
    """Saves the configuration to a YAML file."""
    os.makedirs("config", exist_ok=True)
    now = datetime.now()
    config_filename = f"config/config_{now.strftime('%Y%m%d_%H%M%S')}.yaml"
    with open(config_filename, "w") as f:
        yaml.dump(config, f)
    console.print(f"[bold green]Configuration saved to {config_filename}[/bold green]")
    return config_filename

def get_prompt():
    """Asks the user to provide a prompt."""
    return inquirer.text(message="Enter the prompt you would like to test").execute()

def get_models():
    """Asks the user to select models."""
    try:
        models = ollama.list()["models"]
        model_names = [model["model"] for model in models]
    except Exception as e:
        console.print(f"[bold red]Error getting models from Ollama: {e}[/bold red]")
        return []

    return inquirer.checkbox(
        message="Select the models you would like to test",
        choices=model_names,
    ).execute()

def get_prompts():
    """Asks the user to provide prompts interactively."""
    prompts = []
    prompt = inquirer.text(message="Enter the first prompt you would like to test").execute()
    if not prompt:
        return []
    prompts.append(prompt)

    while inquirer.confirm(message="Do you want to add another prompt?", default=False).execute():
        prompt = inquirer.text(message="Enter the next prompt").execute()
        if prompt:
            prompts.append(prompt)
            
    return prompts

def _get_single_model(message):
    """Helper to ask user to select a single model."""
    try:
        models = ollama.list()["models"]
        model_names = [model["model"] for model in models]
    except Exception as e:
        console.print(f"[bold red]Error getting models from Ollama: {e}[/bold red]")
        return None

    return inquirer.select(
        message=message,
        choices=model_names,
    ).execute()

def get_model():
    """Asks the user to select a model."""
    return _get_single_model("Select the model you would like to test")

def get_evaluation_instructions(message):
    """Asks the user to provide evaluation instructions."""
    return inquirer.text(message=message).execute()

def get_eval_model():
    """Asks the user to select an evaluation model."""
    return _get_single_model("Select the evaluation model")

def get_runs():
    """Asks the user to specify the number of runs."""
    return int(
        inquirer.text(
            message="Enter the number of runs",
            default="1",
            validate=NumberValidator(),
        ).execute()
    )


def get_evaluation_mode():
    """Asks the user to select the evaluation mode."""
    return inquirer.select(
        message="What would you like to do?",
        choices=["one-prompt-many-models", "many-prompts-one-model"],
    ).execute()

if __name__ == "__main__":
    main()